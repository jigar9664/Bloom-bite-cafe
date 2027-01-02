from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.validators import RegexValidator
from django.templatetags.static import static
from rest_framework import serializers

from cafe.models import (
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
from .pricing import resolve_item_pricing
from .cloudinary_utils import build_optimized_cloudinary_url, build_responsive_srcset

User = get_user_model()

_PHONE_VALIDATOR = RegexValidator(
    regex=r"^\+?\d{10,15}$",
    message="Phone number must contain 10 to 15 digits (optional leading +).",
)


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


class CustomerRegisterSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=120)
    email = serializers.EmailField(max_length=254)
    phone_no = serializers.CharField(max_length=15, validators=[_PHONE_VALIDATOR])
    address = serializers.CharField(max_length=255, required=False, default="Ahmedabad", allow_blank=True)
    password = serializers.CharField(write_only=True, min_length=8)

    def validate_email(self, value):
        norm = normalize_email(value)
        if User.objects.filter(username=norm).exists() or User.objects.filter(email__iexact=norm).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return norm

    def validate_password(self, value):
        validate_password(value)
        return value


class RegisterOtpRequestSerializer(serializers.Serializer):
    """Validate registration payload without leaking whether email is already registered."""

    full_name = serializers.CharField(max_length=120)
    email = serializers.EmailField(max_length=254)
    phone_no = serializers.CharField(max_length=15, validators=[_PHONE_VALIDATOR])
    address = serializers.CharField(max_length=255, required=False, default="Ahmedabad", allow_blank=True)
    password = serializers.CharField(write_only=True, min_length=8)

    def validate_email(self, value):
        return normalize_email(value)

    def validate_password(self, value):
        validate_password(value)
        return value


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(write_only=True)

    def validate_email(self, value):
        return normalize_email(value)


class CustomerProfileSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source="user.email", read_only=True)

    class Meta:
        model = Customer
        fields = ("customer_code", "full_name", "email", "phone_no", "address", "created_at")
        read_only_fields = ("customer_code", "email", "created_at")


class PasswordChangeSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True, min_length=8)

    def validate_current_password(self, value):
        user = self.context["request"].user
        if not user.check_password(value):
            raise serializers.ValidationError("Current password is incorrect.")
        return value

    def validate_new_password(self, value):
        validate_password(value, user=self.context["request"].user)
        return value


class MenuCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = MenuCategory
        fields = ("id", "name", "slug", "display_order", "is_active")


class MenuItemSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    category_slug = serializers.CharField(source="category.slug", read_only=True)
    image_url = serializers.SerializerMethodField()
    image_srcset = serializers.SerializerMethodField()
    base_price = serializers.DecimalField(source="price", max_digits=10, decimal_places=2, read_only=True)
    markup_percentage = serializers.SerializerMethodField()
    markup_amount = serializers.SerializerMethodField()
    selling_price = serializers.SerializerMethodField()
    markup_scope = serializers.SerializerMethodField()

    class Meta:
        model = MenuItem
        fields = (
            "id",
            "item_code",
            "name",
            "description",
            "price",
            "base_price",
            "markup_percentage",
            "markup_amount",
            "selling_price",
            "markup_scope",
            "image_path",
            "cloudinary_url",
            "cloudinary_public_id",
            "image_url",
            "image_srcset",
            "is_available",
            "category",
            "category_name",
            "category_slug",
            "updated_at",
        )
        read_only_fields = ("updated_at", "cloudinary_url", "cloudinary_public_id")

    def _pricing(self, obj):
        maps = self.context.get("markup_maps")
        cache_attr = "_cached_pricing"
        if not hasattr(obj, cache_attr):
            setattr(obj, cache_attr, resolve_item_pricing(obj, maps))
        return getattr(obj, cache_attr)

    def get_markup_percentage(self, obj):
        return f"{self._pricing(obj)['markup_percentage']:.2f}"

    def get_markup_amount(self, obj):
        return f"{self._pricing(obj)['markup_amount']:.2f}"

    def get_selling_price(self, obj):
        return f"{self._pricing(obj)['selling_price']:.2f}"

    def get_markup_scope(self, obj):
        return self._pricing(obj)["markup_scope"]

    def get_image_url(self, obj):
        if getattr(obj, "cloudinary_url", ""):
            return build_optimized_cloudinary_url(obj.cloudinary_url, width=600)
        path = obj.image_path or "cafe/images/coffee-cappuccino.jpg"
        return static(path)

    def get_image_srcset(self, obj):
        if getattr(obj, "cloudinary_url", ""):
            return build_responsive_srcset(obj.cloudinary_url)
        return ""

    def validate_price(self, value):
        if value is None or value <= 0:
            raise serializers.ValidationError("Price must be greater than ₹0.")
        return value

    def validate_category(self, value):
        if not value.is_active:
            raise serializers.ValidationError("Selected category is inactive.")
        return value

    def validate_image_path(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            return "cafe/images/coffee-cappuccino.jpg"
        if cleaned.startswith("images/"):
            cleaned = "cafe/" + cleaned
        if ".." in cleaned or "\\" in cleaned or "://" in cleaned or not cleaned.startswith("cafe/images/"):
            raise serializers.ValidationError("Image path must be a safe path under cafe/images/.")
        lower = cleaned.lower()
        if not lower.endswith((".jpg", ".jpeg", ".png", ".webp")):
            raise serializers.ValidationError("Image path must end with .jpg, .jpeg, .png, or .webp.")
        return cleaned


class CafeTableSerializer(serializers.ModelSerializer):
    class Meta:
        model = CafeTable
        fields = ("id", "table_label", "capacity", "is_active")


class CartItemSerializer(serializers.ModelSerializer):
    menu_item_id = serializers.IntegerField(source="menu_item.id", read_only=True)
    item_code = serializers.CharField(source="menu_item.item_code", read_only=True)
    name = serializers.CharField(source="menu_item.name", read_only=True)
    base_price = serializers.DecimalField(source="menu_item.price", max_digits=10, decimal_places=2, read_only=True)
    markup_percentage = serializers.SerializerMethodField()
    markup_amount = serializers.SerializerMethodField()
    price = serializers.SerializerMethodField()
    selling_price = serializers.SerializerMethodField()
    is_available = serializers.BooleanField(source="menu_item.is_available", read_only=True)
    image_url = serializers.SerializerMethodField()
    line_total = serializers.SerializerMethodField()

    class Meta:
        model = CartItem
        fields = (
            "id",
            "menu_item_id",
            "item_code",
            "name",
            "base_price",
            "markup_percentage",
            "markup_amount",
            "price",
            "selling_price",
            "is_available",
            "image_url",
            "quantity",
            "line_total",
        )

    def _pricing(self, obj):
        maps = self.context.get("markup_maps")
        cache_attr = "_cached_cart_pricing"
        if not hasattr(obj, cache_attr):
            setattr(obj, cache_attr, resolve_item_pricing(obj.menu_item, maps))
        return getattr(obj, cache_attr)

    def get_markup_percentage(self, obj):
        return f"{self._pricing(obj)['markup_percentage']:.2f}"

    def get_markup_amount(self, obj):
        return f"{self._pricing(obj)['markup_amount']:.2f}"

    def get_price(self, obj):
        return f"{self._pricing(obj)['selling_price']:.2f}"

    def get_selling_price(self, obj):
        return f"{self._pricing(obj)['selling_price']:.2f}"

    def get_image_url(self, obj):
        if getattr(obj.menu_item, "cloudinary_url", ""):
            return build_optimized_cloudinary_url(obj.menu_item.cloudinary_url, width=200)
        return static(obj.menu_item.image_path or "cafe/images/coffee-cappuccino.jpg")

    def get_line_total(self, obj):
        return f"{self._pricing(obj)['selling_price'] * obj.quantity:.2f}"


class CartItemAddSerializer(serializers.Serializer):
    menu_item_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=50, default=1)


class CartItemUpdateSerializer(serializers.Serializer):
    quantity = serializers.IntegerField(min_value=0, max_value=50)


class OrderItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderItem
        fields = (
            "id",
            "menu_item",
            "item_name_snapshot",
            "base_price_snapshot",
            "markup_percentage_snapshot",
            "markup_amount_snapshot",
            "unit_price_snapshot",
            "quantity",
            "line_total",
        )


class PaymentSerializer(serializers.ModelSerializer):
    order_number = serializers.CharField(source="order.order_number", read_only=True)
    customer_name = serializers.SerializerMethodField()

    def get_customer_name(self, obj):
        if obj.customer_id:
            return obj.customer.full_name
        return obj.order.guest_name or "Walk-in Guest"

    class Meta:
        model = Payment
        fields = (
            "id",
            "order",
            "order_number",
            "customer_name",
            "transaction_ref",
            "payment_method",
            "payment_status",
            "amount",
            "masked_details",
            "paid_at",
            "created_at",
        )


class OrderSerializer(serializers.ModelSerializer):
    customer_name = serializers.SerializerMethodField()

    def get_customer_name(self, obj):
        return obj.display_customer_name
    table_label = serializers.CharField(source="table.table_label", read_only=True, default=None)
    items = OrderItemSerializer(many=True, read_only=True)
    payments = PaymentSerializer(many=True, read_only=True)

    class Meta:
        model = Order
        fields = (
            "id",
            "order_number",
            "customer_name",
            "service_type",
            "table",
            "table_label",
            "order_status",
            "subtotal_amount",
            "discount_amount",
            "coupon_code_snapshot",
            "total_amount",
            "notes",
            "items",
            "payments",
            "created_at",
        )


class DirectOrderItemSerializer(serializers.Serializer):
    menu_item_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=50, default=1)


class CheckoutSerializer(serializers.Serializer):
    service_type = serializers.ChoiceField(choices=Order.ServiceType.choices, default=Order.ServiceType.DINE_IN)
    table_id = serializers.IntegerField(required=False, allow_null=True)
    payment_method = serializers.ChoiceField(choices=Payment.Method.choices)
    masked_details = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    coupon_code = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    notes = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    direct_item = DirectOrderItemSerializer(required=False, allow_null=True, default=None)
    dining_session_id = serializers.IntegerField(required=False, allow_null=True, min_value=1, default=None)

    def validate(self, attrs):
        service_type = attrs.get("service_type")
        table_id = attrs.get("table_id")
        dining_session_id = attrs.get("dining_session_id")
        if service_type == Order.ServiceType.DINE_IN and not table_id and not dining_session_id:
            raise serializers.ValidationError({"table_id": "Please select a table for dine-in orders."})
        if service_type == Order.ServiceType.COUNTER_PICKUP:
            attrs["table_id"] = None
        return attrs


class AdminOrderStatusSerializer(serializers.Serializer):
    order_status = serializers.ChoiceField(choices=Order.Status.choices)


class AdminPaymentStatusSerializer(serializers.Serializer):
    payment_status = serializers.ChoiceField(choices=Payment.Status.choices)


class RazorpayInitiateSerializer(serializers.Serializer):
    order_id = serializers.IntegerField(min_value=1)


class RazorpayVerifySerializer(serializers.Serializer):
    order_id = serializers.IntegerField(min_value=1)
    razorpay_order_id = serializers.CharField(max_length=120)
    razorpay_payment_id = serializers.CharField(max_length=120)
    razorpay_signature = serializers.CharField(max_length=256)


class RazorpayFailureSerializer(serializers.Serializer):
    order_id = serializers.IntegerField(min_value=1)
    razorpay_order_id = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True, default="Payment failed or cancelled")


class RazorpayReconcileSerializer(serializers.Serializer):
    order_id = serializers.IntegerField(min_value=1)


class EventPackageSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventPackage
        fields = [
            "id",
            "name",
            "price",
            "max_guests",
            "default_duration_minutes",
            "is_full_lounge",
            "description",
        ]


class ReservationSerializer(serializers.ModelSerializer):
    table_label = serializers.CharField(source="table.table_label", read_only=True)
    table_capacity = serializers.IntegerField(source="table.capacity", read_only=True)
    customer_name = serializers.CharField(source="customer.full_name", read_only=True)
    customer_email = serializers.EmailField(source="customer.user.email", read_only=True)
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = Reservation
        fields = [
            "id",
            "reservation_code",
            "customer_name",
            "customer_email",
            "table",
            "table_label",
            "table_capacity",
            "reservation_date",
            "start_time",
            "duration_minutes",
            "end_time",
            "guest_count",
            "special_request",
            "status",
            "can_cancel",
            "created_at",
        ]

    def get_can_cancel(self, obj) -> bool:
        return obj.can_cancel()


class ReservationCreateSerializer(serializers.Serializer):
    table_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    reservation_date = serializers.DateField()
    start_time = serializers.TimeField()
    duration_minutes = serializers.IntegerField(min_value=30, max_value=240, default=60)
    guest_count = serializers.IntegerField(min_value=1, max_value=8)
    special_request = serializers.CharField(max_length=400, required=False, allow_blank=True, default="")


class EventBookingSerializer(serializers.ModelSerializer):
    package_name = serializers.CharField(source="package.name", read_only=True)
    is_full_lounge = serializers.BooleanField(source="package.is_full_lounge", read_only=True)
    table_label = serializers.CharField(source="table.table_label", read_only=True, default="Full Lounge")
    customer_name = serializers.CharField(source="customer.full_name", read_only=True)
    customer_email = serializers.EmailField(source="customer.user.email", read_only=True)
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = EventBooking
        fields = [
            "id",
            "booking_code",
            "customer_name",
            "customer_email",
            "package",
            "package_name",
            "is_full_lounge",
            "table",
            "table_label",
            "package_price_snapshot",
            "event_type",
            "event_date",
            "start_time",
            "duration_minutes",
            "end_time",
            "guest_count",
            "special_request",
            "booking_status",
            "can_cancel",
            "created_at",
        ]

    def get_can_cancel(self, obj) -> bool:
        return obj.can_cancel()


class EventBookingCreateSerializer(serializers.Serializer):
    package_id = serializers.IntegerField(min_value=1)
    table_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    event_type = serializers.CharField(max_length=50)
    event_date = serializers.DateField()
    start_time = serializers.TimeField()
    guest_count = serializers.IntegerField(min_value=1, max_value=26)
    special_request = serializers.CharField(max_length=400, required=False, allow_blank=True, default="")


class AdminBookingStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=Reservation.Status.choices)


class PublicFeedbackSerializer(serializers.ModelSerializer):
    author_display_name = serializers.SerializerMethodField()
    order_number = serializers.CharField(source="order.order_number", read_only=True)

    class Meta:
        model = Feedback
        fields = [
            "id",
            "feedback_code",
            "author_display_name",
            "order_number",
            "rating",
            "review",
            "created_at",
        ]

    def get_author_display_name(self, obj) -> str:
        parts = (obj.customer.full_name or "Guest").strip().split()
        if len(parts) >= 2:
            return f"{parts[0]} {parts[-1][0].upper()}."
        return parts[0] if parts else "Guest"


class CustomerFeedbackSerializer(serializers.ModelSerializer):
    order_number = serializers.CharField(source="order.order_number", read_only=True)

    class Meta:
        model = Feedback
        fields = [
            "id",
            "feedback_code",
            "order",
            "order_number",
            "rating",
            "review",
            "is_published",
            "created_at",
        ]


class FeedbackCreateSerializer(serializers.Serializer):
    order_id = serializers.IntegerField(min_value=1)
    rating = serializers.IntegerField(min_value=1, max_value=5)
    review = serializers.CharField(max_length=1000)

    def validate_review(self, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Please write a short review before submitting.")
        return cleaned


class AdminFeedbackSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.full_name", read_only=True)
    order_number = serializers.CharField(source="order.order_number", read_only=True)

    class Meta:
        model = Feedback
        fields = [
            "id",
            "feedback_code",
            "customer_name",
            "order_number",
            "rating",
            "review",
            "is_published",
            "created_at",
        ]


class AdminFeedbackModerationSerializer(serializers.Serializer):
    is_published = serializers.BooleanField()


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = [
            "id",
            "notification_type",
            "title",
            "message",
            "is_read",
            "related_object_id",
            "created_at",
        ]


class MarkupRuleSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True, default="")
    menu_item_name = serializers.CharField(source="menu_item.name", read_only=True, default="")

    class Meta:
        model = MarkupRule
        fields = [
            "id",
            "name",
            "scope",
            "category",
            "category_name",
            "menu_item",
            "menu_item_name",
            "percentage",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        scope = attrs.get("scope", getattr(self.instance, "scope", None))
        cat = attrs.get("category", getattr(self.instance, "category", None))
        item = attrs.get("menu_item", getattr(self.instance, "menu_item", None))
        if scope == MarkupRule.Scope.GLOBAL:
            attrs["category"] = None
            attrs["menu_item"] = None
        elif scope == MarkupRule.Scope.CATEGORY:
            if not cat:
                raise serializers.ValidationError({"category": "Select a category for category-wise markup."})
            attrs["menu_item"] = None
        elif scope == MarkupRule.Scope.ITEM:
            if not item:
                raise serializers.ValidationError({"menu_item": "Select a menu item for item-wise markup."})
            attrs["category"] = None
        return attrs


class CouponSerializer(serializers.ModelSerializer):
    redemptions_count = serializers.SerializerMethodField()
    category_ids = serializers.PrimaryKeyRelatedField(
        source="categories", many=True, queryset=MenuCategory.objects.all(), required=False
    )
    item_ids = serializers.PrimaryKeyRelatedField(
        source="items", many=True, queryset=MenuItem.objects.all(), required=False
    )

    class Meta:
        model = Coupon
        fields = [
            "id",
            "code",
            "description",
            "discount_type",
            "discount_value",
            "min_order_amount",
            "max_discount_amount",
            "scope",
            "category_ids",
            "item_ids",
            "valid_from",
            "valid_until",
            "total_usage_limit",
            "per_customer_limit",
            "is_active",
            "redemptions_count",
            "created_at",
        ]
        read_only_fields = ("created_at",)

    def get_redemptions_count(self, obj) -> int:
        return obj.redemptions.filter(status=CouponRedemption.Status.APPLIED).count()

    def validate_code(self, value: str) -> str:
        cleaned = (value or "").strip().upper()
        if not cleaned:
            raise serializers.ValidationError("Coupon code is required.")
        return cleaned

    def validate(self, attrs):
        d_type = attrs.get("discount_type", getattr(self.instance, "discount_type", None))
        d_val = attrs.get("discount_value", getattr(self.instance, "discount_value", None))
        v_from = attrs.get("valid_from", getattr(self.instance, "valid_from", None))
        v_until = attrs.get("valid_until", getattr(self.instance, "valid_until", None))
        if d_type == Coupon.DiscountType.PERCENT and d_val and d_val > 100:
            raise serializers.ValidationError({"discount_value": "Percentage discount cannot exceed 100%."})
        if v_from and v_until and v_until <= v_from:
            raise serializers.ValidationError({"valid_until": "Expiry date/time must be after valid_from."})
        return attrs


class CouponPreviewSerializer(serializers.Serializer):
    coupon_code = serializers.CharField(max_length=32)


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate_email(self, value: str) -> str:
        return (value or "").strip().lower()


class PasswordResetConfirmSerializer(serializers.Serializer):
    otp = serializers.RegexField(
        regex=r"^\d{6}$",
        error_messages={"invalid": "Enter the 6-digit password reset code."},
    )
    new_password = serializers.CharField(write_only=True, min_length=8, max_length=128)
    confirm_password = serializers.CharField(write_only=True, min_length=8, max_length=128)

    def validate(self, attrs):
        if attrs["new_password"] != attrs["confirm_password"]:
            raise serializers.ValidationError({"confirm_password": "New passwords do not match."})
        validate_password(attrs["new_password"])
        return attrs


class RegisterOtpVerifySerializer(serializers.Serializer):
    otp = serializers.RegexField(
        regex=r"^\d{6}$",
        error_messages={"invalid": "Enter the 6-digit verification code."},
    )
