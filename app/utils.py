import math
from decimal import Decimal


def haversine_km(lat1, lng1, lat2, lng2) -> Decimal:
    """Calculate distance in kilometers between two GPS points."""
    r = 6371.0
    phi1 = math.radians(float(lat1))
    phi2 = math.radians(float(lat2))
    dphi = math.radians(float(lat2) - float(lat1))
    dlambda = math.radians(float(lng2) - float(lng1))

    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    distance = max(r * c, 1.0)
    return Decimal(str(round(distance, 2)))


def estimate_ride_fare(vehicle_category, distance_km: Decimal, duration_min: int, user=None, promo_offer=None):
    raw_fare = (
        vehicle_category.base_fare
        + (distance_km * vehicle_category.per_km_rate)
        + (Decimal(duration_min) * vehicle_category.per_min_rate)
    )
    base_fare = max(raw_fare, vehicle_category.minimum_fare).quantize(Decimal('0.01'))

    discount = Decimal('0.00')
    if promo_offer and promo_offer.is_valid_now():
        discount += promo_offer.calculate_discount(base_fare)

    if user and getattr(user, 'is_zipo_one_member', False):
        zipo_one_discount = (base_fare * Decimal('0.10')).quantize(Decimal('0.01'))
        discount += zipo_one_discount

    discount = min(discount, base_fare)
    total_fare = (base_fare - discount).quantize(Decimal('0.01'))
    return base_fare, discount, total_fare


def format_rating_value(avg_val):
    """Format a dynamic average rating cleanly (e.g. 4 -> '4', 4.5 -> '4.5', None -> None)."""
    if avg_val is None:
        return None
    dec = Decimal(str(avg_val)).quantize(Decimal('0.01'))
    formatted = f'{dec:f}'.rstrip('0').rstrip('.')
    return formatted or '0'


def get_driver_actual_rating(driver):
    """Return average rating exclusively from actual rider reviews, or None if never rated."""
    if not driver:
        return None
    from django.db.models import Avg
    from .models import Ride

    avg = Ride.objects.filter(
        driver=driver, user_rating_given__isnull=False
    ).aggregate(avg=Avg('user_rating_given'))['avg']
    return format_rating_value(avg)


def get_user_actual_rating(user):
    """Return average rating from actual driver ratings given to this rider, or None if never rated."""
    if not user:
        return None
    from django.db.models import Avg
    from .models import Ride

    avg = Ride.objects.filter(
        user=user, driver_rating_given__isnull=False
    ).aggregate(avg=Avg('driver_rating_given'))['avg']
    return format_rating_value(avg)


