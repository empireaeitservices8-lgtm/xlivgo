from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .views import (
    AccountProfileView,
    CompleteProfileView,
    EmergencyContactDetailView,
    EmergencyContactListCreateView,
    HomeDashboardView,
    JoinZipoOneView,
    LocationUpdateView,
    LogoutView,
    NearbyDriversView,
    NotificationListView,
    NotificationMarkAllReadView,
    NotificationMarkReadView,
    PaymentMethodDetailView,
    PaymentMethodListCreateView,
    PaymentMethodSetDefaultView,
    PromoOfferListView,
    ReferralInfoView,
    RideCancelView,
    RideCompleteView,
    RideDetailView,
    RideEstimateView,
    RideListCreateView,
    RideRateView,
    RideRebookView,
    SafetySOSView,
    SavedPlaceDetailView,
    SavedPlaceListCreateView,
    SendOTPView,
    SocialLoginView,
    SupportTicketListCreateView,
    ValidatePromoView,
    VehicleCategoryListView,
    VerifyOTPView,
    WalletDashboardView,
    WalletTopUpView,
    WalletTransactionListView,
)

urlpatterns = [
    # Auth & Onboarding
    path('auth/send-otp/', SendOTPView.as_view(), name='send-otp'),
    path('auth/verify-otp/', VerifyOTPView.as_view(), name='verify-otp'),
    path('auth/social-login/', SocialLoginView.as_view(), name='social-login'),
    path('auth/complete-profile/', CompleteProfileView.as_view(), name='complete-profile'),
    path('auth/token/refresh/', TokenRefreshView.as_view(), name='token-refresh'),
    path('auth/logout/', LogoutView.as_view(), name='logout'),

    # Home, Location & Drivers
    path('location/update/', LocationUpdateView.as_view(), name='location-update'),
    path('home/', HomeDashboardView.as_view(), name='home-dashboard'),
    path('vehicle-categories/', VehicleCategoryListView.as_view(), name='vehicle-categories'),
    path('drivers/nearby/', NearbyDriversView.as_view(), name='nearby-drivers'),

    # Rides & Activity
    path('rides/estimate/', RideEstimateView.as_view(), name='ride-estimate'),
    path('rides/', RideListCreateView.as_view(), name='ride-list-create'),
    path('rides/<int:pk>/', RideDetailView.as_view(), name='ride-detail'),
    path('rides/<int:pk>/rebook/', RideRebookView.as_view(), name='ride-rebook'),
    path('rides/<int:pk>/cancel/', RideCancelView.as_view(), name='ride-cancel'),
    path('rides/<int:pk>/complete/', RideCompleteView.as_view(), name='ride-complete'),
    path('rides/<int:pk>/rate/', RideRateView.as_view(), name='ride-rate'),

    # Wallet & Payment Methods
    path('wallet/', WalletDashboardView.as_view(), name='wallet-dashboard'),
    path('wallet/top-up/', WalletTopUpView.as_view(), name='wallet-top-up'),
    path('wallet/transactions/', WalletTransactionListView.as_view(), name='wallet-transactions'),
    path('payment-methods/', PaymentMethodListCreateView.as_view(), name='payment-method-list-create'),
    path('payment-methods/<int:pk>/', PaymentMethodDetailView.as_view(), name='payment-method-detail'),
    path(
        'payment-methods/<int:pk>/set-default/',
        PaymentMethodSetDefaultView.as_view(),
        name='payment-method-set-default',
    ),

    # Notifications
    path('notifications/', NotificationListView.as_view(), name='notification-list'),
    path('notifications/<int:pk>/read/', NotificationMarkReadView.as_view(), name='notification-read'),
    path('notifications/read-all/', NotificationMarkAllReadView.as_view(), name='notification-read-all'),

    # Account, Saved Places, Offers, Referral, Safety & Help
    path('account/profile/', AccountProfileView.as_view(), name='account-profile'),
    path('account/zipo-one/join/', JoinZipoOneView.as_view(), name='join-zipo-one'),
    path('account/referral/', ReferralInfoView.as_view(), name='referral-info'),
    path('saved-places/', SavedPlaceListCreateView.as_view(), name='saved-place-list-create'),
    path('saved-places/<int:pk>/', SavedPlaceDetailView.as_view(), name='saved-place-detail'),
    path('offers/', PromoOfferListView.as_view(), name='promo-offer-list'),
    path('offers/validate/', ValidatePromoView.as_view(), name='promo-offer-validate'),
    path('safety/contacts/', EmergencyContactListCreateView.as_view(), name='emergency-contact-list'),
    path('safety/contacts/<int:pk>/', EmergencyContactDetailView.as_view(), name='emergency-contact-detail'),
    path('safety/sos/', SafetySOSView.as_view(), name='safety-sos'),
    path('help/tickets/', SupportTicketListCreateView.as_view(), name='support-ticket-list'),
]

