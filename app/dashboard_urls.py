from django.urls import path

from .dashboard_views import (
    dashboard_driver_detail,
    dashboard_drivers,
    dashboard_home,
    dashboard_incentives,
    dashboard_login,
    dashboard_logout,
    dashboard_notifications,
    dashboard_offers,
    dashboard_rides,
    dashboard_support,
    dashboard_users,
    dashboard_vehicles,
    dashboard_wallets,
)

urlpatterns = [
    path('login/', dashboard_login, name='dashboard-login'),
    path('logout/', dashboard_logout, name='dashboard-logout'),
    path('', dashboard_home, name='dashboard-home'),
    path('users/', dashboard_users, name='dashboard-users'),
    path('drivers/', dashboard_drivers, name='dashboard-drivers'),
    path('drivers/<int:pk>/', dashboard_driver_detail, name='dashboard-driver-detail'),
    path('rides/', dashboard_rides, name='dashboard-rides'),
    path('vehicles/', dashboard_vehicles, name='dashboard-vehicles'),
    path('offers/', dashboard_offers, name='dashboard-offers'),
    path('incentives/', dashboard_incentives, name='dashboard-incentives'),
    path('wallets/', dashboard_wallets, name='dashboard-wallets'),
    path('notifications/', dashboard_notifications, name='dashboard-notifications'),
    path('support/', dashboard_support, name='dashboard-support'),
]

