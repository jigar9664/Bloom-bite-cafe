import logging
import sys
import threading
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, close_old_connections, transaction
from django.utils import timezone
from django.utils.html import escape

from cafe.models import OutboundEmail, Payment

logger = logging.getLogger(__name__)


def _is_smtp_ready() -> bool:
    mailer = getattr(settings, "MAILERS", {}).get("default", {})
    opts = mailer.get("OPTIONS") or {}
    host = (opts.get("host") or "").strip()
    backend = (mailer.get("BACKEND") or "").strip()
    if backend == "django.core.mail.backends.locmem.EmailBackend":
        return True
    if not host or backend in {
        "django.core.mail.backends.console.EmailBackend",
        "django.core.mail.backends.dummy.EmailBackend",
    }:
        return False
    if backend == "django.core.mail.backends.smtp.EmailBackend":
        if not ((opts.get("username") or "").strip() and (opts.get("password") or "").strip()):
            return False
    return True


def _render_branded_email(
    title: str,
    greeting_name: str,
    summary_text: str,
    detail_rows: list[tuple[str, str]],
    badge_text: str = "",
    notice_text: str = "",
) -> tuple[str, str]:
    """Build branded black, gold, and white HTML email plus plain-text fallback (no localhost URLs)."""
    safe_name = escape((greeting_name or "Guest").strip())
    safe_title = escape(title)
    safe_summary = escape(summary_text)

    badge_html = (
        f'<div style="display:inline-block;padding:4px 10px;border-radius:999px;background:rgba(255,190,51,0.16);'
        f'border:1px solid #d49a3a;color:#ffbe33;font-size:12px;font-weight:bold;margin-bottom:12px;">'
        f'{escape(badge_text)}</div>'
        if badge_text
        else ""
    )

    notice_html = (
        f'<div style="padding:10px 12px;border-radius:8px;background:rgba(212,154,58,0.14);'
        f'border:1px solid #d49a3a;color:#f3c669;font-size:12.5px;margin:14px 0;">'
        f'{escape(notice_text)}</div>'
        if notice_text
        else ""
    )

    rows_html = "".join(
        f'<tr><td style="padding:7px 8px;border-bottom:1px solid #332e2a;color:#bfb7ae;font-size:13px;">{escape(k)}</td>'
        f'<td style="padding:7px 8px;border-bottom:1px solid #332e2a;color:#fffaf2;font-size:13px;text-align:right;font-weight:600;">{escape(v)}</td></tr>'
        for k, v in detail_rows
    )
    table_html = (
        f'<table style="width:100%;border-collapse:collapse;margin:12px 0;">{rows_html}</table>'
        if rows_html
        else ""
    )

    html_body = (
        '<div style="font-family:Arial,sans-serif;background:#111111;padding:24px;color:#fffaf2;">'
        '<div style="max-width:560px;margin:0 auto;background:#1c1917;border:1px solid #d49a3a;border-radius:12px;padding:24px;">'
        '<div style="font-size:13px;letter-spacing:1px;text-transform:uppercase;color:#d49a3a;margin-bottom:6px;">Bloom &amp; Bite Cafe</div>'
        f'<h2 style="margin:0 0 10px;color:#fffaf2;font-size:21px;">{safe_title}</h2>'
        f'{badge_html}'
        f'<p style="margin:0 0 10px;font-size:14px;color:#e7e0d8;">Hello {safe_name},</p>'
        f'<p style="margin:0 0 12px;font-size:14px;color:#e7e0d8;line-height:1.5;">{safe_summary}</p>'
        f'{table_html}'
        f'{notice_html}'
        '<p style="margin:16px 0 0;font-size:12px;color:#a89f95;">Khokhra, Maninagar, Ahmedabad - 380008 &middot; Dine-in &amp; Counter Pickup Only (8:00 AM - 10:30 PM IST)</p>'
        '</div></div>'
    )

    text_lines = [
        "Bloom & Bite Cafe",
        title,
        f"({badge_text})" if badge_text else "",
        "",
        f"Hello {(greeting_name or 'Guest').strip()},",
        summary_text,
        "",
    ]
    for k, v in detail_rows:
        text_lines.append(f"- {k}: {v}")
    if notice_text:
        text_lines.extend(["", notice_text])
    text_lines.extend(["", "Khokhra, Maninagar, Ahmedabad - 380008 | Dine-in & Counter Pickup Only"])
    text_body = "\n".join(line for line in text_lines if line is not None)
    return html_body, text_body


def process_outbound_email(email_id: int) -> bool:
    """Claim and deliver a queued OutboundEmail atomically with lease-based locking; never raises."""
    now = timezone.now()
    try:
        with transaction.atomic():
            item = (
                OutboundEmail.objects.select_for_update()
                .filter(pk=email_id)
                .first()
            )
            if not item:
                return False
            is_due_pending = item.status == OutboundEmail.Status.PENDING
            is_stale_processing = (
                item.status == OutboundEmail.Status.PROCESSING
                and item.next_retry_at is not None
                and item.next_retry_at <= now
            )
            if not (is_due_pending or is_stale_processing):
                return False
            if item.attempts >= item.max_attempts:
                item.status = OutboundEmail.Status.FAILED
                item.next_retry_at = None
                item.save(update_fields=["status", "next_retry_at", "updated_at"])
                return False
            # Claim row with a 5-minute processing lease so simultaneous workers skip it
            item.status = OutboundEmail.Status.PROCESSING
            item.next_retry_at = now + timedelta(minutes=5)
            item.save(update_fields=["status", "next_retry_at", "updated_at"])
            recipient = item.recipient_email
            subject = item.subject
            text_body = item.text_body
            html_body = item.html_body

        if not _is_smtp_ready():
            with transaction.atomic():
                item = OutboundEmail.objects.select_for_update().get(pk=email_id)
                item.attempts += 1
                item.last_error = "SMTP email delivery is not configured."
                if item.attempts >= item.max_attempts:
                    item.status = OutboundEmail.Status.FAILED
                    item.next_retry_at = None
                else:
                    item.status = OutboundEmail.Status.PENDING
                    item.next_retry_at = timezone.now() + timedelta(minutes=2 * item.attempts)
                item.save(update_fields=["attempts", "last_error", "status", "next_retry_at", "updated_at"])
            return False

        msg = EmailMultiAlternatives(
            subject=subject,
            body=text_body,
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "Bloom & Bite Cafe <hello@bloomandbitecafe.in>"),
            to=[recipient],
        )
        msg.attach_alternative(html_body, "text/html")
        msg.send(fail_silently=False)

        with transaction.atomic():
            item = OutboundEmail.objects.select_for_update().get(pk=email_id)
            item.status = OutboundEmail.Status.SENT
            item.attempts += 1
            item.sent_at = timezone.now()
            item.last_error = ""
            item.next_retry_at = None
            item.save(update_fields=["status", "attempts", "sent_at", "last_error", "next_retry_at", "updated_at"])
        return True
    except Exception as exc:
        err_msg = str(exc)[:250]
        logger.warning("OutboundEmail %s delivery failed: %s", email_id, err_msg)
        try:
            with transaction.atomic():
                item = OutboundEmail.objects.select_for_update().filter(pk=email_id).first()
                if item and item.status in {OutboundEmail.Status.PENDING, OutboundEmail.Status.PROCESSING}:
                    item.attempts += 1
                    item.last_error = err_msg
                    if item.attempts >= item.max_attempts:
                        item.status = OutboundEmail.Status.FAILED
                        item.next_retry_at = None
                    else:
                        item.status = OutboundEmail.Status.PENDING
                        item.next_retry_at = timezone.now() + timedelta(minutes=2 * item.attempts)
                    item.save(update_fields=["attempts", "last_error", "status", "next_retry_at", "updated_at"])
        except Exception:
            pass
        return False


def _dispatch_async(email_id: int) -> None:
    if getattr(settings, "BB_SYNC_EMAIL_QUEUE", False):
        process_outbound_email(email_id)
        return
    if "test" in sys.argv:
        return

    def _worker():
        close_old_connections()
        try:
            process_outbound_email(email_id)
        finally:
            close_old_connections()

    t = threading.Thread(target=_worker, daemon=True)
    t.start()


def enqueue_transactional_email(
    recipient_email: str,
    email_type: str,
    dedupe_key: str,
    subject: str,
    text_body: str,
    html_body: str,
) -> OutboundEmail | None:
    """Persist an email idempotently and dispatch only after DB commit."""
    clean_email = (recipient_email or "").strip().lower()
    if not clean_email:
        return None
    if OutboundEmail.objects.filter(dedupe_key=dedupe_key).exists():
        return None
    try:
        obj = OutboundEmail.objects.create(
            recipient_email=clean_email,
            email_type=email_type,
            dedupe_key=dedupe_key[:140],
            subject=subject[:160],
            text_body=text_body,
            html_body=html_body,
            next_retry_at=timezone.now(),
        )
    except IntegrityError:
        return None

    transaction.on_commit(lambda eid=obj.id: _dispatch_async(eid))
    return obj


def process_pending_email_queue(limit: int = 50) -> dict:
    """Process due PENDING emails and recover stale PROCESSING rows after server restarts."""
    now = timezone.now()
    due_ids = list(
        OutboundEmail.objects.filter(
            status=OutboundEmail.Status.PENDING,
        )
        .filter(next_retry_at__isnull=True)
        .values_list("id", flat=True)[:limit]
    )
    due_retry_ids = list(
        OutboundEmail.objects.filter(
            status__in=[OutboundEmail.Status.PENDING, OutboundEmail.Status.PROCESSING],
            next_retry_at__lte=now,
        ).values_list("id", flat=True)[:limit]
    )
    all_ids = list(dict.fromkeys(due_ids + due_retry_ids))[:limit]
    sent = 0
    failed = 0
    for eid in all_ids:
        if process_outbound_email(eid):
            sent += 1
        else:
            failed += 1
    return {"processed": len(all_ids), "sent": sent, "failed_or_requeued": failed}


def queue_welcome_email(customer) -> OutboundEmail | None:
    html_b, text_b = _render_branded_email(
        title="Welcome to Bloom & Bite Cafe",
        greeting_name=customer.full_name,
        badge_text=f"Member {customer.customer_code}",
        summary_text="Your in-cafe customer account is verified and ready. Browse our menu, place table or counter orders, and book tables or events.",
        detail_rows=[
            ("Customer Code", customer.customer_code),
            ("Registered Email", customer.user.email),
            ("Service Mode", "In-Cafe Dine-In & Counter Pickup"),
        ],
    )
    return enqueue_transactional_email(
        recipient_email=customer.user.email,
        email_type="WELCOME",
        dedupe_key=f"welcome_cust_{customer.id}",
        subject="Welcome to Bloom & Bite Cafe",
        text_body=text_b,
        html_body=html_b,
    )


def queue_order_placed_email(order) -> OutboundEmail | None:
    payments = list(order.payments.all())
    pay = payments[0] if payments else None
    is_zero = order.total_amount <= Decimal("0.00")
    if is_zero:
        pay_text = "Fully Discounted & Settled (₹0.00)"
        badge = "Settled ₹0.00"
        notice = ""
    elif pay and pay.payment_method == Payment.Method.CASH:
        pay_text = f"Cash at Counter — {pay.payment_status}"
        badge = "Cash Pending"
        notice = "Please pay at the cafe counter when your order is ready."
    elif pay:
        pay_text = f"{pay.get_payment_method_display()} (Razorpay Test Mode) — {pay.payment_status}"
        badge = "Razorpay Test Mode · Payment Pending"
        notice = "Online checkout uses Razorpay Test Mode. No real money is charged."
    else:
        pay_text = "Pending"
        badge = "Pending"
        notice = ""

    items_summary = ", ".join(f"{it.quantity}x {it.item_name_snapshot}" for it in order.items.all())
    service_text = order.table.table_label if order.table else "Counter Pickup"
    rows = [
        ("Order Reference", order.order_number),
        ("Service", service_text),
        ("Items", items_summary or "In-cafe order"),
        ("Subtotal", f"₹{order.subtotal_amount:.2f}"),
    ]
    if order.discount_amount > Decimal("0.00"):
        code_txt = f" ({order.coupon_code_snapshot})" if order.coupon_code_snapshot else ""
        rows.append((f"Coupon Discount{code_txt}", f"-₹{order.discount_amount:.2f}"))
    rows.extend([("Total Payable", f"₹{order.total_amount:.2f}"), ("Payment Status", pay_text)])

    html_b, text_b = _render_branded_email(
        title=f"Order {order.order_number} Placed",
        greeting_name=order.customer.full_name,
        badge_text=badge,
        summary_text="We have received your in-cafe order and started preparing it.",
        detail_rows=rows,
        notice_text=notice,
    )
    return enqueue_transactional_email(
        recipient_email=order.customer.user.email,
        email_type="ORDER_PLACED",
        dedupe_key=f"order_placed_{order.id}",
        subject=f"Order {order.order_number} Placed — Bloom & Bite Cafe",
        text_body=text_b,
        html_body=html_b,
    )


def queue_payment_confirmed_email(payment) -> OutboundEmail | None:
    order = payment.order
    is_cash = payment.payment_method == Payment.Method.CASH
    badge = "Cash Payment Confirmed" if is_cash else "Razorpay Test Mode — Paid"
    notice = (
        "Confirmed at cafe counter."
        if is_cash
        else "RAZORPAY TEST MODE RECEIPT — Simulated test transaction; no real money charged."
    )
    rows = [
        ("Receipt / Order Ref", order.order_number),
        ("Transaction Ref", payment.transaction_ref or "-"),
        ("Payment Method", payment.get_payment_method_display()),
        ("Payment Status", payment.payment_status),
    ]
    for it in order.items.all():
        rows.append((f"{it.quantity}x {it.item_name_snapshot}", f"₹{it.line_total:.2f}"))
    rows.append(("Subtotal", f"₹{order.subtotal_amount:.2f}"))
    if order.discount_amount > Decimal("0.00"):
        rows.append(("Discount", f"-₹{order.discount_amount:.2f}"))
    rows.append(("Total Paid", f"₹{payment.amount:.2f}"))

    html_b, text_b = _render_branded_email(
        title=f"Payment Receipt — {order.order_number}",
        greeting_name=order.customer.full_name,
        badge_text=badge,
        summary_text=f"Your payment of ₹{payment.amount:.2f} for order {order.order_number} is confirmed.",
        detail_rows=rows,
        notice_text=notice,
    )
    return enqueue_transactional_email(
        recipient_email=order.customer.user.email,
        email_type="PAYMENT_CONFIRMED",
        dedupe_key=f"payment_paid_{payment.id}",
        subject=f"Payment Receipt ({order.order_number}) — Bloom & Bite Cafe",
        text_body=text_b,
        html_body=html_b,
    )


def queue_order_status_email(order, new_status: str) -> OutboundEmail | None:
    if new_status == "READY":
        etype = "ORDER_READY"
        dkey = f"order_ready_{order.id}"
        title = f"Order {order.order_number} is Ready"
        summary = "Your order is ready for table service or counter pickup."
        badge = "Ready Now"
    elif new_status == "CANCELLED":
        etype = "ORDER_CANCELLED"
        dkey = f"order_cancelled_{order.id}"
        title = f"Order {order.order_number} Cancelled"
        summary = "Your order has been cancelled."
        badge = "Cancelled"
    else:
        return None

    rows = [
        ("Order Reference", order.order_number),
        ("Service", order.table.table_label if order.table else "Counter Pickup"),
        ("Total Amount", f"₹{order.total_amount:.2f}"),
        ("Order Status", order.get_order_status_display()),
    ]
    html_b, text_b = _render_branded_email(
        title=title,
        greeting_name=order.customer.full_name,
        badge_text=badge,
        summary_text=summary,
        detail_rows=rows,
    )
    return enqueue_transactional_email(
        recipient_email=order.customer.user.email,
        email_type=etype,
        dedupe_key=dkey,
        subject=f"{title} — Bloom & Bite Cafe",
        text_body=text_b,
        html_body=html_b,
    )


def queue_reservation_email(reservation, event_kind: str) -> OutboundEmail | None:
    if event_kind == "REQUESTED":
        etype = "RESERVATION_REQUESTED"
        dkey = f"res_req_{reservation.id}"
        title = f"Reservation {reservation.reservation_code} Requested"
        summary = "Your table reservation request has been received and is pending confirmation."
        badge = "Pending Confirmation"
    elif event_kind == "CONFIRMED":
        etype = "RESERVATION_CONFIRMED"
        dkey = f"res_conf_{reservation.id}"
        title = f"Reservation {reservation.reservation_code} Confirmed"
        summary = "Your table reservation has been confirmed by our cafe team."
        badge = "Confirmed"
    elif event_kind == "CANCELLED":
        etype = "BOOKING_CANCELLED"
        dkey = f"res_cancel_{reservation.id}"
        title = f"Reservation {reservation.reservation_code} Cancelled"
        summary = "Your table reservation has been cancelled."
        badge = "Cancelled"
    else:
        return None

    rows = [
        ("Reservation Code", reservation.reservation_code),
        ("Table", reservation.table.table_label),
        ("Date", str(reservation.reservation_date)),
        ("Time", reservation.start_time.strftime("%H:%M")),
        ("Guests", str(reservation.guest_count)),
        ("Status", reservation.get_status_display()),
    ]
    html_b, text_b = _render_branded_email(
        title=title,
        greeting_name=reservation.customer.full_name,
        badge_text=badge,
        summary_text=summary,
        detail_rows=rows,
    )
    return enqueue_transactional_email(
        recipient_email=reservation.customer.user.email,
        email_type=etype,
        dedupe_key=dkey,
        subject=f"{title} — Bloom & Bite Cafe",
        text_body=text_b,
        html_body=html_b,
    )


def queue_event_booking_email(booking, event_kind: str) -> OutboundEmail | None:
    if event_kind == "CONFIRMED":
        etype = "EVENT_CONFIRMED"
        dkey = f"evt_conf_{booking.id}"
        title = f"Event Booking {booking.booking_code} Confirmed"
        summary = "Your event booking has been confirmed by our cafe team."
        badge = "Confirmed"
    elif event_kind == "CANCELLED":
        etype = "BOOKING_CANCELLED"
        dkey = f"evt_cancel_{booking.id}"
        title = f"Event Booking {booking.booking_code} Cancelled"
        summary = "Your event booking has been cancelled."
        badge = "Cancelled"
    else:
        return None

    rows = [
        ("Booking Code", booking.booking_code),
        ("Package", booking.package.name),
        ("Event Type", booking.event_type),
        ("Date", str(booking.event_date)),
        ("Time", booking.start_time.strftime("%H:%M")),
        ("Guests", str(booking.guest_count)),
        ("Package Price", f"₹{booking.package_price_snapshot:.2f}"),
        ("Status", booking.get_booking_status_display()),
    ]
    html_b, text_b = _render_branded_email(
        title=title,
        greeting_name=booking.customer.full_name,
        badge_text=badge,
        summary_text=summary,
        detail_rows=rows,
    )
    return enqueue_transactional_email(
        recipient_email=booking.customer.user.email,
        email_type=etype,
        dedupe_key=dkey,
        subject=f"{title} — Bloom & Bite Cafe",
        text_body=text_b,
        html_body=html_b,
    )
