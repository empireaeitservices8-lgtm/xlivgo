import json
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import user_passes_test
from django.db.models import Count, Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .internal_sync import (
    DriverBackendClient,
    DriverBackendError,
    RemoteObject,
    is_remote_driver_backend_enabled,
    wrap_remote_bank_account,
    wrap_remote_document,
    wrap_remote_driver,
    wrap_remote_payout,
)
from .models import (
    Driver,
    DriverBankAccount,
    DriverDocument,
    DriverIncentive,
    DriverPayout,
    EmergencyContact,
    Notification,
    PromoOffer,
    Ride,
    SupportTicket,
    User,
    VehicleCategory,
    Wallet,
    WalletTransaction,
)


def is_super_admin(user):
    return user.is_authenticated and (user.is_superuser or user.is_staff)


superadmin_required = user_passes_test(is_super_admin, login_url='/dashboard/login/')


def dashboard_login(request):
    if is_super_admin(request.user):
        return redirect('dashboard-home')

    error = None
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        user = authenticate(request, username=username, password=password)
        if user and (user.is_superuser or user.is_staff):
            login(request, user)
            return redirect('dashboard-home')
        error = 'Invalid super admin credentials.'

    return render(request, 'dashboard/login.html', {'error': error})


def dashboard_logout(request):
    logout(request)
    return redirect('dashboard-login')


@superadmin_required
def dashboard_home(request):
    total_users = User.objects.filter(is_superuser=False).count()
    total_drivers = Driver.objects.count()
    online_drivers = Driver.objects.filter(is_online=True).count()
    if is_remote_driver_backend_enabled():
        try:
            remote_summary = DriverBackendClient().list_drivers(status_filter='all')
            remote_counts = remote_summary.get('counts') or {}
            total_drivers = remote_counts.get('all', total_drivers)
            online_drivers = remote_counts.get('online', online_drivers)
        except DriverBackendError:
            pass
    total_rides = Ride.objects.count()
    completed_rides = Ride.objects.filter(status='completed').count()
    total_revenue = (
        Ride.objects.filter(status='completed').aggregate(total=Sum('total_fare'))['total']
        or Decimal('0.00')
    )
    active_offers = PromoOffer.objects.filter(is_active=True).count()
    open_tickets = SupportTicket.objects.filter(status='open').count()

    recent_rides = Ride.objects.select_related('user', 'driver', 'vehicle_category')[:8]
    recent_transactions = WalletTransaction.objects.select_related('wallet__user')[:6]

    category_stats = list(
        VehicleCategory.objects.annotate(ride_count=Count('rides')).values('name', 'ride_count')
    )
    cat_labels = [c['name'] for c in category_stats]
    cat_counts = [c['ride_count'] for c in category_stats]

    status_stats = (
        Ride.objects.values('status').annotate(count=Count('id')).order_by('-count')
    )
    status_labels = [s['status'].replace('_', ' ').title() for s in status_stats]
    status_counts = [s['count'] for s in status_stats]

    context = {
        'active_page': 'home',
        'total_users': total_users,
        'total_drivers': total_drivers,
        'online_drivers': online_drivers,
        'total_rides': total_rides,
        'completed_rides': completed_rides,
        'total_revenue': total_revenue,
        'active_offers': active_offers,
        'open_tickets': open_tickets,
        'recent_rides': recent_rides,
        'recent_transactions': recent_transactions,
        'cat_labels_json': json.dumps(cat_labels),
        'cat_counts_json': json.dumps(cat_counts),
        'status_labels_json': json.dumps(status_labels),
        'status_counts_json': json.dumps(status_counts),
    }
    return render(request, 'dashboard/index.html', context)


@superadmin_required
def dashboard_users(request):
    if request.method == 'POST':
        user_id = request.POST.get('user_id')
        action = request.POST.get('action')
        target = get_object_or_404(User, id=user_id, is_superuser=False)
        label = target.full_name or target.phone_number or target.username
        if action == 'toggle_active':
            target.is_active = not target.is_active
            target.save(update_fields=['is_active'])
            messages.success(request, f'Updated status for {label}.')
        elif action == 'toggle_zipo_one':
            target.is_zipo_one_member = not target.is_zipo_one_member
            target.zipo_one_expires_at = (
                timezone.now() + timedelta(days=30) if target.is_zipo_one_member else None
            )
            target.save(update_fields=['is_zipo_one_member', 'zipo_one_expires_at'])
            messages.success(request, f'Updated Premium Pass for {label}.')
        elif action in ('approve_driver', 'reject_driver'):
            drv = getattr(target, 'driver_profile', None)
            if not drv and target.phone_number:
                drv = Driver.objects.filter(phone_number=target.phone_number).first()
            if drv:
                if action == 'approve_driver':
                    drv.approval_status = 'approved'
                    drv.documents_verified = True
                    drv.background_check_completed = True
                    drv.is_available = True
                    drv.save(update_fields=['approval_status', 'documents_verified', 'background_check_completed', 'is_available'])
                    Notification.objects.create(
                        user=target,
                        notification_type='general',
                        title="You're approved!",
                        body='Your driver profile has been approved. You can now go online.',
                    )
                    messages.success(request, f'Driver {drv.full_name or drv.phone_number} approved.')
                else:
                    drv.approval_status = 'rejected'
                    drv.is_online = False
                    drv.is_available = False
                    drv.save(update_fields=['approval_status', 'is_online', 'is_available'])
                    Notification.objects.create(
                        user=target,
                        notification_type='general',
                        title='Application update',
                        body='Your driver application was rejected. Please update your details.',
                    )
                    messages.success(request, f'Driver {drv.full_name or drv.phone_number} rejected.')
        return redirect('dashboard-users')

    q = request.GET.get('q', '').strip()
    role_filter = request.GET.get('role', 'all')
    users = User.objects.filter(is_superuser=False).select_related('wallet', 'driver_profile').order_by('-created_at')
    if role_filter == 'drivers':
        users = users.filter(driver_profile__isnull=False)
    elif role_filter == 'riders':
        users = users.filter(driver_profile__isnull=True)
    elif role_filter == 'pending':
        users = users.filter(driver_profile__approval_status__in=['pending', 'under_review'])
    if q:
        users = users.filter(
            Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(phone_number__icontains=q)
            | Q(email__icontains=q)
            | Q(driver_profile__full_name__icontains=q)
        )
    return render(
        request,
        'dashboard/users.html',
        {'active_page': 'users', 'users': users, 'q': q, 'role_filter': role_filter},
    )


@superadmin_required
def dashboard_drivers(request):
    if is_remote_driver_backend_enabled():
        client = DriverBackendClient()
        if request.method == 'POST':
            action = request.POST.get('action')
            try:
                if action == 'add_driver':
                    cat_id = request.POST.get('vehicle_category')
                    cat_obj = VehicleCategory.objects.filter(id=cat_id).first() if cat_id else None
                    client.create_driver(
                        {
                            'full_name': request.POST.get('full_name', '').strip(),
                            'phone_number': request.POST.get('phone_number', '').strip(),
                            'city': request.POST.get('city', '').strip(),
                            'vehicle_category': cat_id,
                            'vehicle_category_slug': cat_obj.slug if cat_obj else '',
                            'vehicle_model': request.POST.get('vehicle_model', '').strip(),
                            'vehicle_color': request.POST.get('vehicle_color', 'White').strip(),
                            'plate_number': request.POST.get('plate_number', '').strip().upper(),
                        }
                    )
                    messages.success(request, 'New driver added and approved.')
                elif action == 'toggle_online':
                    driver_id = int(request.POST.get('driver_id'))
                    res = client.update_driver_status(driver_id)
                    messages.success(request, res.get('message', 'Driver status updated.'))
                elif action == 'set_approval':
                    driver_id = int(request.POST.get('driver_id'))
                    new_status = request.POST.get('approval_status')
                    rejection_reason = request.POST.get('rejection_reason', '').strip()
                    if new_status == 'approved':
                        res = client.approve_driver(driver_id)
                        messages.success(request, res.get('message', 'Driver approved.'))
                    elif new_status == 'rejected':
                        res = client.reject_driver(driver_id, rejection_reason=rejection_reason)
                        messages.success(request, res.get('message', 'Driver rejected.'))
            except DriverBackendError as exc:
                messages.error(request, exc.message)
            return redirect('dashboard-drivers')

        status_filter = request.GET.get('status', 'all')
        q = request.GET.get('q', '').strip()
        try:
            payload = client.list_drivers(status_filter=status_filter, q=q)
            counts = payload.get('counts') or {
                'all': 0,
                'pending': 0,
                'under_review': 0,
                'approved': 0,
                'rejected': 0,
            }
            drivers = [wrap_remote_driver(item) for item in payload.get('drivers', [])]
            remote_cats = payload.get('categories') or []
            categories = (
                [RemoteObject(c) for c in remote_cats]
                if remote_cats
                else VehicleCategory.objects.filter(is_active=True)
            )
        except DriverBackendError as exc:
            messages.error(request, f'Driver Backend sync error: {exc.message}')
            counts = {'all': 0, 'pending': 0, 'under_review': 0, 'approved': 0, 'rejected': 0}
            drivers = []
            categories = VehicleCategory.objects.filter(is_active=True)

        return render(
            request,
            'dashboard/drivers.html',
            {
                'active_page': 'drivers',
                'drivers': drivers,
                'categories': categories,
                'status_filter': status_filter,
                'counts': counts,
                'q': q,
            },
        )

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'add_driver':
            cat = get_object_or_404(VehicleCategory, id=request.POST.get('vehicle_category'))
            Driver.objects.create(
                full_name=request.POST.get('full_name', '').strip(),
                phone_number=request.POST.get('phone_number', '').strip(),
                city=request.POST.get('city', '').strip(),
                vehicle_category=cat,
                vehicle_model=request.POST.get('vehicle_model', '').strip(),
                vehicle_color=request.POST.get('vehicle_color', 'White').strip(),
                plate_number=request.POST.get('plate_number', '').strip().upper(),
                approval_status='approved',
                documents_verified=True,
                background_check_completed=True,
            )
            messages.success(request, 'New driver added and approved.')
        elif action == 'toggle_online':
            drv = get_object_or_404(Driver, id=request.POST.get('driver_id'))
            if drv.approval_status != 'approved':
                messages.error(request, 'Only approved drivers can be switched online.')
                return redirect('dashboard-drivers')
            drv.is_online = not drv.is_online
            drv.is_available = drv.is_online
            drv.save(update_fields=['is_online', 'is_available'])
            messages.success(request, f'{drv.full_name or drv.phone_number} is now {"Online" if drv.is_online else "Offline"}.')
        elif action == 'set_approval':
            drv = get_object_or_404(Driver, id=request.POST.get('driver_id'))
            new_status = request.POST.get('approval_status')
            rejection_reason = request.POST.get('rejection_reason', '').strip()
            if new_status in ['approved', 'rejected', 'under_review', 'pending']:
                drv.approval_status = new_status
                if new_status == 'approved':
                    drv.is_available = True
                elif new_status == 'rejected':
                    drv.is_online = False
                    drv.is_available = False
                drv.save(update_fields=['approval_status', 'is_online', 'is_available'])
                if new_status == 'rejected' and rejection_reason:
                    drv.documents.exclude(status='verified').update(rejection_reason=rejection_reason)
                if drv.user:
                    if new_status == 'approved':
                        body = 'Your driver profile has been approved. You can now go online.'
                    elif new_status == 'rejected' and rejection_reason:
                        body = f'Your driver application was rejected. Reason: {rejection_reason}'
                    else:
                        body = f'Your driver application status is now {drv.get_approval_status_display()}.'
                    Notification.objects.create(
                        user=drv.user,
                        notification_type='general',
                        title="You're approved!" if new_status == 'approved' else 'Application update',
                        body=body,
                    )
                messages.success(request, f'{drv.full_name or drv.phone_number} marked as {drv.get_approval_status_display()}.')
        return redirect('dashboard-drivers')

    status_filter = request.GET.get('status', 'all')
    q = request.GET.get('q', '').strip()
    all_drivers = Driver.objects.select_related('vehicle_category', 'user').order_by('-created_at')
    counts = {
        'all': all_drivers.count(),
        'pending': all_drivers.filter(approval_status='pending').count(),
        'under_review': all_drivers.filter(approval_status='under_review').count(),
        'approved': all_drivers.filter(approval_status='approved').count(),
        'rejected': all_drivers.filter(approval_status='rejected').count(),
    }
    drivers = all_drivers
    if status_filter in ('pending', 'under_review', 'approved', 'rejected'):
        drivers = drivers.filter(approval_status=status_filter)
    if q:
        drivers = drivers.filter(
            Q(full_name__icontains=q)
            | Q(phone_number__icontains=q)
            | Q(email__icontains=q)
            | Q(plate_number__icontains=q)
            | Q(city__icontains=q)
        )
    categories = VehicleCategory.objects.filter(is_active=True)
    return render(
        request,
        'dashboard/drivers.html',
        {
            'active_page': 'drivers',
            'drivers': drivers,
            'categories': categories,
            'status_filter': status_filter,
            'counts': counts,
            'q': q,
        },
    )


@superadmin_required
def dashboard_driver_detail(request, pk):
    if is_remote_driver_backend_enabled():
        client = DriverBackendClient()
        if request.method == 'POST':
            action = request.POST.get('action')
            try:
                if action == 'update_doc':
                    res = client.update_driver_verification(
                        pk,
                        {
                            'action': 'update_doc',
                            'doc_id': request.POST.get('doc_id'),
                            'doc_status': request.POST.get('doc_status', ''),
                            'rejection_reason': request.POST.get('rejection_reason', '').strip(),
                        },
                    )
                    messages.success(request, res.get('message', 'Document updated.'))
                elif action == 'quick_approval':
                    new_status = request.POST.get('approval_status')
                    rejection_reason = request.POST.get('rejection_reason', '').strip()
                    if new_status == 'approved':
                        res = client.approve_driver(pk)
                        messages.success(request, res.get('message', 'Driver approved.'))
                    elif new_status == 'rejected':
                        res = client.reject_driver(pk, rejection_reason=rejection_reason)
                        messages.success(request, res.get('message', 'Driver rejected.'))
                elif action == 'update_verification':
                    res = client.update_driver_verification(
                        pk,
                        {
                            'action': 'update_verification',
                            'approval_status': request.POST.get('approval_status', ''),
                            'vehicle_inspection_status': request.POST.get('vehicle_inspection_status', ''),
                            'documents_verified': request.POST.get('documents_verified') == 'on',
                            'background_check_completed': request.POST.get('background_check_completed') == 'on',
                        },
                    )
                    messages.success(request, res.get('message', 'Verification updated.'))
            except DriverBackendError as exc:
                if exc.status_code == 404:
                    raise Http404('Driver not found in Driver Backend.') from exc
                messages.error(request, exc.message)
            return redirect('dashboard-driver-detail', pk=pk)

        try:
            payload = client.get_driver_detail(pk)
        except DriverBackendError as exc:
            if exc.status_code == 404:
                raise Http404('Driver not found in Driver Backend.') from exc
            messages.error(request, f'Driver Backend error: {exc.message}')
            return redirect('dashboard-drivers')

        driver = wrap_remote_driver(payload['driver'])
        documents = [wrap_remote_document(doc) for doc in payload.get('documents', [])]
        bank_accounts = [wrap_remote_bank_account(b) for b in payload.get('bank_accounts', [])]
        payouts = [wrap_remote_payout(p) for p in payload.get('payouts', [])]
        return render(
            request,
            'dashboard/driver_detail.html',
            {
                'active_page': 'drivers',
                'driver': driver,
                'documents': documents,
                'bank_accounts': bank_accounts,
                'payouts': payouts,
                'approval_choices': Driver.APPROVAL_STATUS_CHOICES,
                'inspection_choices': Driver.INSPECTION_STATUS_CHOICES,
            },
        )

    driver = get_object_or_404(Driver.objects.select_related('vehicle_category', 'user'), pk=pk)
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'update_doc':
            doc = get_object_or_404(DriverDocument, pk=request.POST.get('doc_id'), driver=driver)
            doc.status = request.POST.get('doc_status', doc.status)
            doc.rejection_reason = request.POST.get('rejection_reason', '').strip()
            doc.save(update_fields=['status', 'rejection_reason'])
            all_verified = driver.documents.exists() and not driver.documents.exclude(status='verified').exists()
            driver.documents_verified = all_verified
            driver.save(update_fields=['documents_verified'])
            messages.success(request, f'{doc.get_doc_type_display()} updated to {doc.get_status_display()}.')
        elif action == 'quick_approval':
            new_status = request.POST.get('approval_status')
            rejection_reason = request.POST.get('rejection_reason', '').strip()
            if new_status in ('approved', 'rejected'):
                driver.approval_status = new_status
                if new_status == 'approved':
                    driver.is_available = True
                else:
                    driver.is_online = False
                    driver.is_available = False
                driver.save(
                    update_fields=[
                        'approval_status',
                        'is_online',
                        'is_available',
                    ]
                )
                if new_status == 'rejected' and rejection_reason:
                    driver.documents.exclude(status='verified').update(rejection_reason=rejection_reason)
                if driver.user:
                    if new_status == 'approved':
                        body = 'Your driver profile has been approved. You can now go online.'
                    elif rejection_reason:
                        body = f'Your driver application was rejected. Reason: {rejection_reason}'
                    else:
                        body = 'Your driver application was rejected. Please update your details.'
                    Notification.objects.create(
                        user=driver.user,
                        notification_type='general',
                        title="You're approved!" if new_status == 'approved' else 'Application update',
                        body=body,
                    )
                messages.success(
                    request,
                    f'{driver.full_name or driver.phone_number} marked as {driver.get_approval_status_display()}.',
                )
        elif action == 'update_verification':
            new_status = request.POST.get('approval_status', driver.approval_status)
            driver.approval_status = new_status
            driver.documents_verified = request.POST.get('documents_verified') == 'on'
            driver.background_check_completed = request.POST.get('background_check_completed') == 'on'
            driver.vehicle_inspection_status = request.POST.get(
                'vehicle_inspection_status', driver.vehicle_inspection_status
            )
            if new_status == 'approved':
                driver.is_available = True
            elif new_status == 'rejected':
                driver.is_online = False
                driver.is_available = False
            driver.save(
                update_fields=[
                    'approval_status',
                    'documents_verified',
                    'background_check_completed',
                    'vehicle_inspection_status',
                    'is_online',
                    'is_available',
                ]
            )
            if driver.user and new_status in ('approved', 'rejected'):
                Notification.objects.create(
                    user=driver.user,
                    notification_type='general',
                    title="You're approved!" if new_status == 'approved' else 'Application update',
                    body='Your driver profile has been approved. You can now go online.'
                    if new_status == 'approved'
                    else f'Your driver application status is now {driver.get_approval_status_display()}.',
                )
            messages.success(request, f'Verification updated for {driver.full_name or driver.phone_number}.')
        return redirect('dashboard-driver-detail', pk=driver.pk)

    documents = driver.documents.all()
    bank_accounts = driver.bank_accounts.all()
    payouts = driver.payouts.all()[:10]
    return render(
        request,
        'dashboard/driver_detail.html',
        {
            'active_page': 'drivers',
            'driver': driver,
            'documents': documents,
            'bank_accounts': bank_accounts,
            'payouts': payouts,
            'approval_choices': Driver.APPROVAL_STATUS_CHOICES,
            'inspection_choices': Driver.INSPECTION_STATUS_CHOICES,
        },
    )


@superadmin_required
def dashboard_incentives(request):
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'create_incentive':
            mult_raw = request.POST.get('multiplier', '').strip()
            DriverIncentive.objects.create(
                title=request.POST.get('title', '').strip(),
                subtitle=request.POST.get('subtitle', '').strip(),
                incentive_type=request.POST.get('incentive_type', 'weekly_quest'),
                target_trips=int(request.POST.get('target_trips') or 20),
                bonus_amount=Decimal(request.POST.get('bonus_amount') or '0'),
                multiplier=Decimal(mult_raw) if mult_raw else None,
                time_window=request.POST.get('time_window', '').strip(),
                valid_until=timezone.now() + timedelta(days=7),
                is_active=True,
            )
            messages.success(request, 'Driver incentive created.')
        elif action == 'toggle_active':
            inc = get_object_or_404(DriverIncentive, id=request.POST.get('incentive_id'))
            inc.is_active = not inc.is_active
            inc.save(update_fields=['is_active'])
            messages.success(request, f'Incentive "{inc.title}" updated.')
        return redirect('dashboard-incentives')

    incentives = DriverIncentive.objects.all()
    return render(
        request,
        'dashboard/incentives.html',
        {
            'active_page': 'incentives',
            'incentives': incentives,
            'type_choices': DriverIncentive.INCENTIVE_TYPE_CHOICES,
        },
    )


@superadmin_required
def dashboard_rides(request):
    if request.method == 'POST':
        ride = get_object_or_404(Ride, id=request.POST.get('ride_id'))
        new_status = request.POST.get('status')
        valid_statuses = [choice[0] for choice in Ride.STATUS_CHOICES]
        if new_status in valid_statuses:
            ride.status = new_status
            if new_status == 'completed':
                ride.completed_at = timezone.now()
                ride.payment_status = 'paid'
            ride.save()
            messages.success(request, f'Ride #{ride.id} updated to {ride.get_status_display()}.')
        return redirect('dashboard-rides')

    status_filter = request.GET.get('status', 'all')
    rides = Ride.objects.select_related('user', 'driver', 'vehicle_category')
    if status_filter != 'all':
        rides = rides.filter(status=status_filter)

    return render(
        request,
        'dashboard/rides.html',
        {
            'active_page': 'rides',
            'rides': rides,
            'status_filter': status_filter,
            'status_choices': Ride.STATUS_CHOICES,
        },
    )


@superadmin_required
def dashboard_vehicles(request):
    if request.method == 'POST':
        cat = get_object_or_404(VehicleCategory, id=request.POST.get('category_id'))
        cat.base_fare = Decimal(request.POST.get('base_fare', cat.base_fare))
        cat.per_km_rate = Decimal(request.POST.get('per_km_rate', cat.per_km_rate))
        cat.minimum_fare = Decimal(request.POST.get('minimum_fare', cat.minimum_fare))
        cat.eta_minutes = int(request.POST.get('eta_minutes', cat.eta_minutes))
        cat.is_active = request.POST.get('is_active') == 'on'
        cat.save()
        messages.success(request, f'Updated {cat.name} pricing.')
        return redirect('dashboard-vehicles')

    categories = VehicleCategory.objects.all()
    return render(
        request, 'dashboard/vehicles.html', {'active_page': 'vehicles', 'categories': categories}
    )


@superadmin_required
def dashboard_offers(request):
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'create_offer':
            days = int(request.POST.get('valid_days', 30))
            PromoOffer.objects.create(
                code=request.POST.get('code', '').strip().upper(),
                title=request.POST.get('title', '').strip(),
                description=request.POST.get('description', '').strip(),
                discount_type=request.POST.get('discount_type', 'percentage'),
                discount_value=Decimal(request.POST.get('discount_value', '10')),
                max_discount=Decimal(request.POST.get('max_discount') or '150'),
                valid_from=timezone.now(),
                valid_until=timezone.now() + timedelta(days=days),
                is_active=True,
                is_featured=request.POST.get('is_featured') == 'on',
            )
            messages.success(request, 'Promo offer created.')
        elif action == 'toggle_active':
            offer = get_object_or_404(PromoOffer, id=request.POST.get('offer_id'))
            offer.is_active = not offer.is_active
            offer.save(update_fields=['is_active'])
            messages.success(request, f'Offer {offer.code} updated.')
        return redirect('dashboard-offers')

    offers = PromoOffer.objects.all()
    return render(request, 'dashboard/offers.html', {'active_page': 'offers', 'offers': offers})


@superadmin_required
def dashboard_wallets(request):
    if request.method == 'POST':
        action = request.POST.get('action', 'credit_user')
        if action == 'payout_action':
            payout = get_object_or_404(DriverPayout, id=request.POST.get('payout_id'))
            decision = request.POST.get('decision')
            if decision == 'paid' and payout.status != 'paid':
                payout.status = 'paid'
                payout.paid_at = timezone.now()
                payout.save(update_fields=['status', 'paid_at'])
                if payout.driver.user:
                    Notification.objects.create(
                        user=payout.driver.user,
                        notification_type='payment',
                        title='Payout sent',
                        body=f'₹{payout.amount} is on its way to your bank',
                    )
                messages.success(request, f'Payout of ₹{payout.amount} to {payout.driver.full_name} marked Paid.')
            elif decision == 'failed' and payout.status == 'pending':
                payout.status = 'failed'
                payout.save(update_fields=['status'])
                payout.driver.wallet_balance += payout.amount
                payout.driver.save(update_fields=['wallet_balance'])
                messages.success(request, f'Payout rejected and ₹{payout.amount} refunded to {payout.driver.full_name}.')
        else:
            wallet = get_object_or_404(Wallet, id=request.POST.get('wallet_id'))
            amount = Decimal(request.POST.get('amount', '0'))
            note = request.POST.get('note', 'Admin wallet credit').strip() or 'Admin wallet credit'
            if amount > 0:
                wallet.balance += amount
                wallet.save(update_fields=['balance', 'updated_at'])
                WalletTransaction.objects.create(
                    wallet=wallet,
                    title=note,
                    transaction_type='credit',
                    amount=amount,
                )
                messages.success(request, f'Credited ₹{amount} to {wallet.user.full_name}.')
        return redirect('dashboard-wallets')

    wallets = Wallet.objects.select_related('user').filter(user__is_superuser=False)
    transactions = WalletTransaction.objects.select_related('wallet__user')[:30]
    driver_payouts = DriverPayout.objects.select_related('driver', 'bank_account')[:30]
    return render(
        request,
        'dashboard/wallets.html',
        {
            'active_page': 'wallets',
            'wallets': wallets,
            'transactions': transactions,
            'driver_payouts': driver_payouts,
        },
    )


@superadmin_required
def dashboard_notifications(request):
    if request.method == 'POST':
        user_id = request.POST.get('user_id')
        notif_type = request.POST.get('notification_type', 'general')
        title = request.POST.get('title', '').strip()
        body = request.POST.get('body', '').strip()
        if title and body:
            if user_id == 'all':
                targets = User.objects.filter(is_superuser=False)
                Notification.objects.bulk_create([
                    Notification(user=u, notification_type=notif_type, title=title, body=body)
                    for u in targets
                ])
                messages.success(request, f'Notification sent to {targets.count()} rider(s).')
            else:
                target = get_object_or_404(User, id=user_id)
                Notification.objects.create(
                    user=target, notification_type=notif_type, title=title, body=body
                )
                messages.success(request, f'Notification sent to {target.full_name}.')
        return redirect('dashboard-notifications')

    notifications = Notification.objects.select_related('user')[:40]
    users = User.objects.filter(is_superuser=False)
    return render(
        request,
        'dashboard/notifications.html',
        {
            'active_page': 'notifications',
            'notifications': notifications,
            'users': users,
            'type_choices': Notification.NOTIFICATION_TYPE_CHOICES,
        },
    )


@superadmin_required
def dashboard_support(request):
    if request.method == 'POST':
        ticket = get_object_or_404(SupportTicket, id=request.POST.get('ticket_id'))
        ticket.status = request.POST.get('status', ticket.status)
        ticket.save(update_fields=['status', 'updated_at'])
        messages.success(request, f'Ticket #{ticket.id} marked {ticket.get_status_display()}.')
        return redirect('dashboard-support')

    tickets = SupportTicket.objects.select_related('user', 'ride')
    contacts = EmergencyContact.objects.select_related('user')
    return render(
        request,
        'dashboard/support.html',
        {
            'active_page': 'support',
            'tickets': tickets,
            'contacts': contacts,
            'status_choices': SupportTicket.STATUS_CHOICES,
        },
    )

