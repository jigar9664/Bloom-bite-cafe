from django.contrib import admin

from .models import (
    Admin,
    CafeTable,
    Cart,
    CartItem,
    Coupon,
    CouponRedemption,
    Customer,
    EventBooking,
    EventPackage,
    Feedback,
    MarkupRule,
    MenuCategory,
    MenuItem,
    Notification,
    Order,
    OrderItem,
    Payment,
    Reservation,
)


@admin.register(Admin)
class AdminProfileAdmin(admin.ModelAdmin):
    list_display = ("employee_code", "user", "role_title", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("employee_code", "user__username", "role_title")


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("customer_code", "full_name", "user", "phone_no", "address", "created_at")
    search_fields = ("customer_code", "full_name", "user__username", "phone_no")


@admin.register(MenuCategory)
class MenuCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "display_order", "is_active")
    list_filter = ("is_active",)
    prepopulated_fields = {"slug": ("name",)}


@admin.register(MenuItem)
class MenuItemAdmin(admin.ModelAdmin):
    list_display = ("item_code", "name", "category", "price", "is_available", "updated_at")
    list_filter = ("category", "is_available")
    search_fields = ("item_code", "name")


@admin.register(CafeTable)
class CafeTableAdmin(admin.ModelAdmin):
    list_display = ("table_label", "capacity", "is_active")
    list_filter = ("is_active",)


@admin.register(MarkupRule)
class MarkupRuleAdmin(admin.ModelAdmin):
    list_display = ("name", "scope", "category", "menu_item", "percentage", "is_active", "updated_at")
    list_filter = ("scope", "is_active")


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    list_display = ("code", "discount_type", "discount_value", "scope", "is_active", "valid_from", "valid_until")
    list_filter = ("discount_type", "scope", "is_active")
    search_fields = ("code", "description")


@admin.register(CouponRedemption)
class CouponRedemptionAdmin(admin.ModelAdmin):
    list_display = ("coupon", "customer", "order", "discount_amount", "status", "redeemed_at")
    list_filter = ("status",)


class CartItemInline(admin.TabularInline):
    model = CartItem
    extra = 0


@admin.register(Cart)
class CartAdmin(admin.ModelAdmin):
    list_display = ("customer", "updated_at")
    inlines = [CartItemInline]


@admin.register(CartItem)
class CartItemAdmin(admin.ModelAdmin):
    list_display = ("cart", "menu_item", "quantity", "added_at")


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ("line_total",)


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("order_number", "customer", "service_type", "table", "total_amount", "order_status", "created_at")
    list_filter = ("service_type", "order_status", "created_at")
    search_fields = ("order_number", "customer__full_name")
    inlines = [OrderItemInline]


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = ("order", "item_name_snapshot", "unit_price_snapshot", "quantity", "line_total")


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("id", "order", "customer", "payment_method", "payment_status", "amount", "paid_at")
    list_filter = ("payment_method", "payment_status")
    search_fields = ("order__order_number", "transaction_ref")


@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    list_display = ("reservation_code", "customer", "table", "reservation_date", "start_time", "end_time", "guest_count", "status")
    list_filter = ("status", "reservation_date")
    search_fields = ("reservation_code", "customer__full_name")


@admin.register(EventPackage)
class EventPackageAdmin(admin.ModelAdmin):
    list_display = ("name", "price", "max_guests", "default_duration_minutes", "is_full_lounge", "is_active")
    list_filter = ("is_full_lounge", "is_active")


@admin.register(EventBooking)
class EventBookingAdmin(admin.ModelAdmin):
    list_display = ("booking_code", "customer", "package", "table", "event_date", "start_time", "end_time", "guest_count", "booking_status")
    list_filter = ("booking_status", "event_date", "package")
    search_fields = ("booking_code", "customer__full_name", "event_type")


@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = ("feedback_code", "customer", "order", "rating", "is_published", "created_at")
    list_filter = ("rating", "is_published")
    search_fields = ("feedback_code", "customer__full_name")


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("id", "recipient", "notification_type", "title", "is_read", "created_at")
    list_filter = ("notification_type", "is_read")
    search_fields = ("title", "recipient__username")
