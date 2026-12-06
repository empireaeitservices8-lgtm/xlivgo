from decimal import Decimal
from rest_framework import serializers

from .models import (
    Driver,
    EmergencyContact,
    Notification,
    PaymentMethod,
    PromoOffer,
    Ride,
    SavedPlace,
    SupportTicket,
    User,
    VehicleCategory,
    Wallet,
    WalletTransaction,
)


class SendOTPSerializer(serializers.Serializer):
    country_code = serializers.CharField(max_length=8, default='+91')
    phone_number = serializers.CharField(max_length=20)

    def validate_phone_number(self, value):
        cleaned = ''.join(ch for ch in value if ch.isdigit())
        if len(cleaned) < 8 or len(cleaned) > 15:
            raise serializers.ValidationError('Enter a valid mobile number.')
        return cleaned


class VerifyOTPSerializer(serializers.Serializer):
    country_code = serializers.CharField(max_length=8, default='+91')
    phone_number = serializers.CharField(max_length=20)
    otp_code = serializers.CharField(min_length=4, max_length=4)

    def validate_phone_number(self, value):
        return ''.join(ch for ch in value if ch.isdigit())


class SocialLoginSerializer(serializers.Serializer):
    provider = serializers.ChoiceField(choices=['google', 'apple'])
    email = serializers.EmailField()
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default='')
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default='')
    provider_token = serializers.CharField(required=False, allow_blank=True, default='')


class CompleteProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email', 'profile_photo', 'accepted_terms']

    def validate_accepted_terms(self, value):
        if not value:
            raise serializers.ValidationError('You must agree to the Terms of Service and Privacy Policy.')
        return value


class UserProfileSerializer(serializers.ModelSerializer):
    full_name = serializers.ReadOnlyField()

    class Meta:
        model = User
        fields = [
            'id',
            'username',
            'country_code',
            'phone_number',
            'first_name',
            'last_name',
            'full_name',
            'email',
            'profile_photo',
            'rating',
            'is_phone_verified',
            'is_profile_completed',
            'accepted_terms',
            'auth_provider',
            'location_permission_granted',
            'current_lat',
            'current_lng',
            'referral_code',
            'is_zipo_one_member',
            'zipo_one_expires_at',
            'push_notifications_enabled',
            'promo_notifications_enabled',
            'location_sharing_enabled',
            'created_at',
        ]
        read_only_fields = [
            'id',
            'username',
            'phone_number',
            'rating',
            'is_phone_verified',
            'auth_provider',
            'referral_code',
            'is_zipo_one_member',
            'zipo_one_expires_at',
            'created_at',
        ]


class LocationUpdateSerializer(serializers.Serializer):
    latitude = serializers.DecimalField(max_digits=9, decimal_places=6, required=False)
    longitude = serializers.DecimalField(max_digits=9, decimal_places=6, required=False)
    location_permission_granted = serializers.BooleanField(default=True)


class VehicleCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = VehicleCategory
        fields = [
            'id',
            'name',
            'slug',
            'description',
            'icon_name',
            'base_fare',
            'per_km_rate',
            'per_min_rate',
            'minimum_fare',
            'capacity',
            'eta_minutes',
            'is_active',
        ]


class DriverSerializer(serializers.ModelSerializer):
    vehicle_category_name = serializers.CharField(source='vehicle_category.name', read_only=True)

    class Meta:
        model = Driver
        fields = [
            'id',
            'full_name',
            'phone_number',
            'profile_photo',
            'rating',
            'vehicle_category',
            'vehicle_category_name',
            'vehicle_model',
            'vehicle_color',
            'plate_number',
            'current_lat',
            'current_lng',
            'heading',
            'is_online',
            'is_available',
        ]


class SavedPlaceSerializer(serializers.ModelSerializer):
    class Meta:
        model = SavedPlace
        fields = ['id', 'label', 'place_type', 'address', 'latitude', 'longitude', 'created_at']
        read_only_fields = ['id', 'created_at']


class PromoOfferSerializer(serializers.ModelSerializer):
    class Meta:
        model = PromoOffer
        fields = [
            'id',
            'code',
            'title',
            'description',
            'discount_type',
            'discount_value',
            'max_discount',
            'min_ride_fare',
            'max_uses_per_user',
            'valid_from',
            'valid_until',
            'is_active',
            'is_featured',
        ]


class RideEstimateSerializer(serializers.Serializer):
    pickup_lat = serializers.DecimalField(max_digits=9, decimal_places=6)
    pickup_lng = serializers.DecimalField(max_digits=9, decimal_places=6)
    dropoff_lat = serializers.DecimalField(max_digits=9, decimal_places=6)
    dropoff_lng = serializers.DecimalField(max_digits=9, decimal_places=6)
    promo_code = serializers.CharField(max_length=30, required=False, allow_blank=True)


class RideCreateSerializer(serializers.Serializer):
    vehicle_category_id = serializers.IntegerField()
    pickup_address = serializers.CharField(max_length=255)
    pickup_lat = serializers.DecimalField(max_digits=9, decimal_places=6)
    pickup_lng = serializers.DecimalField(max_digits=9, decimal_places=6)
    dropoff_address = serializers.CharField(max_length=255)
    dropoff_lat = serializers.DecimalField(max_digits=9, decimal_places=6)
    dropoff_lng = serializers.DecimalField(max_digits=9, decimal_places=6)
    scheduled_at = serializers.DateTimeField(required=False, allow_null=True)
    promo_code = serializers.CharField(max_length=30, required=False, allow_blank=True)
    payment_method_type = serializers.ChoiceField(
        choices=['wallet', 'card', 'upi', 'cash'], default='wallet'
    )


class RideSerializer(serializers.ModelSerializer):
    vehicle_category = VehicleCategorySerializer(read_only=True)
    driver = DriverSerializer(read_only=True)
    promo_code = serializers.CharField(source='promo_offer.code', read_only=True)

    class Meta:
        model = Ride
        fields = [
            'id',
            'vehicle_category',
            'driver',
            'pickup_address',
            'pickup_lat',
            'pickup_lng',
            'dropoff_address',
            'dropoff_lat',
            'dropoff_lng',
            'status',
            'scheduled_at',
            'distance_km',
            'duration_min',
            'base_fare',
            'discount_amount',
            'total_fare',
            'promo_code',
            'payment_method_type',
            'payment_status',
            'ride_pin',
            'user_rating_given',
            'user_feedback',
            'cancellation_reason',
            'started_at',
            'completed_at',
            'created_at',
        ]


class RideRateSerializer(serializers.Serializer):
    rating = serializers.IntegerField(min_value=1, max_value=5)
    feedback = serializers.CharField(required=False, allow_blank=True, default='')


class RideCancelSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, default='Cancelled by rider')


class WalletTransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = WalletTransaction
        fields = ['id', 'ride', 'title', 'transaction_type', 'amount', 'reference_id', 'created_at']


class WalletSerializer(serializers.ModelSerializer):
    class Meta:
        model = Wallet
        fields = ['balance', 'currency', 'updated_at']


class WalletTopUpSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('10.00'))
    payment_method_id = serializers.IntegerField(required=False, allow_null=True)


class PaymentMethodSerializer(serializers.ModelSerializer):
    display_label = serializers.ReadOnlyField()

    class Meta:
        model = PaymentMethod
        fields = [
            'id',
            'method_type',
            'brand',
            'last4',
            'expiry_month',
            'expiry_year',
            'card_holder_name',
            'upi_id',
            'display_label',
            'is_default',
            'is_verified',
            'created_at',
        ]
        read_only_fields = ['id', 'is_verified', 'created_at']

    def validate(self, attrs):
        method_type = attrs.get('method_type')
        if method_type == 'card' and not attrs.get('last4'):
            raise serializers.ValidationError({'last4': 'Last 4 digits are required for card.'})
        if method_type == 'upi' and not attrs.get('upi_id'):
            raise serializers.ValidationError({'upi_id': 'UPI ID is required for UPI payment method.'})
        return attrs


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = [
            'id',
            'notification_type',
            'title',
            'body',
            'is_read',
            'related_ride',
            'created_at',
        ]


class EmergencyContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmergencyContact
        fields = ['id', 'name', 'phone_number', 'relationship', 'created_at']
        read_only_fields = ['id', 'created_at']


class SupportTicketSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupportTicket
        fields = ['id', 'ride', 'subject', 'message', 'status', 'created_at', 'updated_at']
        read_only_fields = ['id', 'status', 'created_at', 'updated_at']

