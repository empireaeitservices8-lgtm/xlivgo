from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import (
    Driver,
    DriverBankAccount,
    DriverDocument,
    DriverIncentive,
    DriverPayout,
    EmergencyContact,
    Notification,
    OTPVerification,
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

admin.site.site_header = 'XlivGo Admin Panel'
admin.site.site_title = 'XlivGo Admin'
admin.site.index_title = 'XlivGo (xlivgouser & xlivgodriver) Management'


class SavedPlaceInline(admin.TabularInline):
    model = SavedPlace
    extra = 0


class PaymentMethodInline(admin.TabularInline):
    model = PaymentMethod
    extra = 0


class WalletTransactionInline(admin.TabularInline):
    model = WalletTransaction
    extra = 0
    readonly_fields = ('reference_id', 'created_at')


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = (
        'id',
        'username',
        'full_name',
        'country_code',
        'phone_number',
        'email',
        'rating',
        'is_zipo_one_member',
        'is_phone_verified',
        'is_staff',
    )
    list_filter = ('is_staff', 'is_superuser', 'is_active', 'is_zipo_one_member', 'auth_provider')
    search_fields = ('username', 'first_name', 'last_name', 'phone_number', 'email', 'referral_code')
    inlines = [SavedPlaceInline, PaymentMethodInline]
    fieldsets = BaseUserAdmin.fieldsets + (
        (
            'Zipo Rider Profile',
            {
                'fields': (
                    'country_code',
                    'phone_number',
                    'profile_photo',
                    'rating',
                    'is_phone_verified',
                    'is_profile_completed',
                    'accepted_terms',
                    'auth_provider',
                )
            },
        ),
        (
            'Location & Membership',
            {
                'fields': (
                    'location_permission_granted',
                    'current_lat',
                    'current_lng',
                    'referral_code',
                    'referred_by',
                    'is_zipo_one_member',
                    'zipo_one_expires_at',
                )
            },
        ),
        (
            'Preferences',
            {
                'fields': (
                    'push_notifications_enabled',
                    'promo_notifications_enabled',
                    'location_sharing_enabled',
                )
            },
        ),
    )


@admin.register(OTPVerification)
class OTPVerificationAdmin(admin.ModelAdmin):
    list_display = ('id', 'country_code', 'phone_number', 'otp_code', 'is_verified', 'expires_at', 'created_at')
    list_filter = ('is_verified',)
    search_fields = ('phone_number', 'otp_code')


@admin.register(VehicleCategory)
class VehicleCategoryAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'name',
        'slug',
        'base_fare',
        'per_km_rate',
        'minimum_fare',
        'capacity',
        'eta_minutes',
        'is_active',
        'sort_order',
    )
    list_editable = ('base_fare', 'per_km_rate', 'is_active', 'sort_order')
    prepopulated_fields = {'slug': ('name',)}


class DriverDocumentInline(admin.TabularInline):
    model = DriverDocument
    extra = 0


class DriverBankAccountInline(admin.TabularInline):
    model = DriverBankAccount
    extra = 0


@admin.register(Driver)
class DriverAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'full_name',
        'phone_number',
        'approval_status',
        'onboarding_step',
        'documents_verified',
        'vehicle_category',
        'vehicle_model',
        'plate_number',
        'rating',
        'is_online',
        'is_available',
        'created_at',
    )
    list_filter = ('approval_status', 'documents_verified', 'vehicle_category', 'is_online', 'is_available')
    search_fields = ('full_name', 'phone_number', 'email', 'plate_number', 'vehicle_model')
    inlines = [DriverDocumentInline, DriverBankAccountInline]
    actions = ['approve_selected_drivers', 'reject_selected_drivers']

    @admin.action(description='Approve selected drivers')
    def approve_selected_drivers(self, request, queryset):
        queryset.update(
            approval_status='approved',
            documents_verified=True,
            background_check_completed=True,
            is_available=True,
        )

    @admin.action(description='Reject selected drivers')
    def reject_selected_drivers(self, request, queryset):
        queryset.update(approval_status='rejected', is_online=False, is_available=False)


@admin.register(DriverDocument)
class DriverDocumentAdmin(admin.ModelAdmin):
    list_display = ('id', 'driver', 'doc_type', 'status', 'valid_till', 'uploaded_at')
    list_filter = ('doc_type', 'status')
    search_fields = ('driver__full_name', 'driver__phone_number')


@admin.register(DriverBankAccount)
class DriverBankAccountAdmin(admin.ModelAdmin):
    list_display = ('id', 'driver', 'bank_name', 'account_holder_name', 'ifsc_code', 'is_primary')
    search_fields = ('driver__full_name', 'driver__phone_number', 'account_holder_name')


@admin.register(DriverPayout)
class DriverPayoutAdmin(admin.ModelAdmin):
    list_display = ('id', 'driver', 'payout_type', 'amount', 'status', 'created_at', 'paid_at')
    list_filter = ('payout_type', 'status')


@admin.register(DriverIncentive)
class DriverIncentiveAdmin(admin.ModelAdmin):
    list_display = ('id', 'title', 'incentive_type', 'target_trips', 'bonus_amount', 'is_active')
    list_filter = ('incentive_type', 'is_active')


@admin.register(Ride)
class RideAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'user',
        'driver',
        'vehicle_category',
        'dropoff_address',
        'status',
        'total_fare',
        'payment_method_type',
        'payment_status',
        'ride_pin',
        'created_at',
    )
    list_filter = ('status', 'vehicle_category', 'payment_method_type', 'payment_status')
    search_fields = ('user__first_name', 'user__phone_number', 'pickup_address', 'dropoff_address', 'ride_pin')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(Wallet)
class WalletAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'balance', 'currency', 'updated_at')
    search_fields = ('user__username', 'user__first_name', 'user__phone_number')
    inlines = [WalletTransactionInline]


@admin.register(WalletTransaction)
class WalletTransactionAdmin(admin.ModelAdmin):
    list_display = ('id', 'wallet', 'title', 'transaction_type', 'amount', 'reference_id', 'created_at')
    list_filter = ('transaction_type',)
    search_fields = ('title', 'reference_id', 'wallet__user__first_name')


@admin.register(PaymentMethod)
class PaymentMethodAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'method_type', 'display_label', 'is_default', 'is_verified', 'created_at')
    list_filter = ('method_type', 'is_default', 'is_verified')
    search_fields = ('user__first_name', 'last4', 'upi_id')


@admin.register(SavedPlace)
class SavedPlaceAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'label', 'place_type', 'address', 'created_at')
    list_filter = ('place_type',)
    search_fields = ('label', 'address', 'user__first_name')


@admin.register(PromoOffer)
class PromoOfferAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'code',
        'title',
        'discount_type',
        'discount_value',
        'is_featured',
        'is_active',
        'valid_until',
    )
    list_filter = ('discount_type', 'is_active', 'is_featured')
    search_fields = ('code', 'title')


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'notification_type', 'title', 'is_read', 'created_at')
    list_filter = ('notification_type', 'is_read')
    search_fields = ('title', 'body', 'user__first_name')


@admin.register(EmergencyContact)
class EmergencyContactAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'name', 'phone_number', 'relationship', 'created_at')
    search_fields = ('name', 'phone_number', 'user__first_name')


@admin.register(SupportTicket)
class SupportTicketAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'subject', 'status', 'created_at')
    list_filter = ('status',)
    search_fields = ('subject', 'message', 'user__first_name')
