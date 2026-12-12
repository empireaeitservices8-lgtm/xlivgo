from decimal import Decimal
from rest_framework import serializers

from .models import (
    Driver,
    DriverBankAccount,
    DriverDocument,
    DriverIncentive,
    DriverPayout,
    Ride,
)
from .utils import get_driver_actual_rating, get_user_actual_rating


class DriverProfileSerializer(serializers.ModelSerializer):
    vehicle_category_name = serializers.SerializerMethodField()
    rating = serializers.SerializerMethodField()

    def get_vehicle_category_name(self, obj):
        return obj.vehicle_category.name if obj.vehicle_category else ''

    def get_rating(self, obj):
        return get_driver_actual_rating(obj)

    class Meta:
        model = Driver
        fields = [
            'id',
            'full_name',
            'phone_number',
            'email',
            'city',
            'referral_code_used',
            'profile_photo',
            'rating',
            'total_trips',
            'vehicle_category',
            'vehicle_category_name',
            'vehicle_type',
            'vehicle_model',
            'vehicle_year',
            'vehicle_color',
            'plate_number',
            'seats',
            'onboarding_step',
            'approval_status',
        ]
        read_only_fields = [
            'id',
            'phone_number',
            'rating',
            'total_trips',
            'approval_status',
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for opt in ('rating', 'referral_code_used', 'profile_photo', 'vehicle_category', 'vehicle_category_name', 'vehicle_model', 'vehicle_year', 'plate_number'):
            if data.get(opt) in (None, ''):
                data.pop(opt, None)
        return data


class DriverRideSerializer(serializers.ModelSerializer):
    category = serializers.SerializerMethodField()
    rider = serializers.SerializerMethodField()

    class Meta:
        model = Ride
        fields = [
            'id',
            'status',
            'category',
            'rider',
            'pickup_address',
            'pickup_lat',
            'pickup_lng',
            'dropoff_address',
            'dropoff_lat',
            'dropoff_lng',
            'distance_km',
            'duration_min',
            'total_fare',
            'payment_method_type',
            'user_rating_given',
            'user_feedback',
            'cancellation_reason',
        ]

    def get_category(self, obj):
        return obj.vehicle_category.name if obj.vehicle_category else None

    def get_rider(self, obj):
        if not obj.user:
            return None
        rider_data = {
            'name': obj.user.full_name or obj.user.phone_number or obj.user.username,
            'phone_number': obj.user.phone_number,
        }
        actual_rating = get_user_actual_rating(obj.user)
        if actual_rating is not None:
            rider_data['rating'] = actual_rating
        return rider_data

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for opt in ('category', 'rider', 'user_rating_given', 'user_feedback', 'cancellation_reason'):
            if data.get(opt) in (None, ''):
                data.pop(opt, None)
        return data


class DriverPersonalDetailsSerializer(serializers.ModelSerializer):
    class Meta:
        model = Driver
        fields = ['full_name', 'email', 'city', 'referral_code_used', 'profile_photo', 'fcm_token']


class DriverVehicleDetailsSerializer(serializers.ModelSerializer):
    class Meta:
        model = Driver
        fields = [
            'vehicle_type',
            'vehicle_category',
            'vehicle_model',
            'vehicle_year',
            'vehicle_color',
            'plate_number',
            'seats',
        ]


class DriverDocumentSerializer(serializers.ModelSerializer):
    doc_type_label = serializers.CharField(source='get_doc_type_display', read_only=True)

    class Meta:
        model = DriverDocument
        fields = [
            'id',
            'doc_type',
            'doc_type_label',
            'document_file',
            'valid_till',
            'status',
            'rejection_reason',
        ]
        read_only_fields = ['id', 'status', 'rejection_reason']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not data.get('rejection_reason'):
            data.pop('rejection_reason', None)
        if data.get('valid_till') is None:
            data.pop('valid_till', None)
        return data


class DriverBankAccountSerializer(serializers.ModelSerializer):
    masked_account = serializers.ReadOnlyField()

    class Meta:
        model = DriverBankAccount
        fields = [
            'id',
            'account_holder_name',
            'bank_name',
            'account_number',
            'masked_account',
            'ifsc_code',
            'upi_id',
            'is_primary',
        ]
        read_only_fields = ['id']
        extra_kwargs = {
            'account_number': {'write_only': True},
        }


class DriverPayoutSerializer(serializers.ModelSerializer):
    payout_type_label = serializers.CharField(source='get_payout_type_display', read_only=True)
    bank_label = serializers.SerializerMethodField()
    date = serializers.SerializerMethodField()

    def get_bank_label(self, obj):
        return obj.bank_account.masked_account if obj.bank_account else ''

    class Meta:
        model = DriverPayout
        fields = [
            'id',
            'payout_type_label',
            'bank_label',
            'amount',
            'status',
            'date',
        ]

    def get_date(self, obj):
        from django.utils import timezone
        dt = obj.paid_at or obj.created_at
        return timezone.localtime(dt).strftime('%a, %d %b')


class DriverCashOutSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('100.00'))
    bank_account_id = serializers.IntegerField(required=False, allow_null=True)


class DriverStatusUpdateSerializer(serializers.Serializer):
    is_online = serializers.BooleanField()
    latitude = serializers.DecimalField(max_digits=9, decimal_places=6, required=False)
    longitude = serializers.DecimalField(max_digits=9, decimal_places=6, required=False)
    heading = serializers.FloatField(required=False)


class DriverStartRideSerializer(serializers.Serializer):
    ride_pin = serializers.CharField(min_length=4, max_length=4)


class DriverIncentiveSerializer(serializers.ModelSerializer):
    class Meta:
        model = DriverIncentive
        fields = [
            'id',
            'title',
            'subtitle',
            'incentive_type',
            'target_trips',
            'bonus_amount',
            'multiplier',
            'time_window',
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for opt in ('multiplier', 'time_window'):
            if data.get(opt) in (None, ''):
                data.pop(opt, None)
        return data

