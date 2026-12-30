from django.core.management.base import BaseCommand

from cafe.api.email_queue import process_pending_email_queue


class Command(BaseCommand):
    help = "Process due pending/retryable transactional emails in OutboundEmail."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=50, help="Maximum queued emails to process in one batch.")

    def handle(self, *args, **options):
        res = process_pending_email_queue(limit=max(1, options["limit"]))
        self.stdout.write(
            self.style.SUCCESS(
                f"Processed={res['processed']} Sent={res['sent']} FailedOrRequeued={res['failed_or_requeued']}"
            )
        )
