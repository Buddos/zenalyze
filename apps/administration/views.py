from django.conf import settings
from django.core.exceptions import ValidationError
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.views.decorators.http import require_POST
import os
import requests as http_requests

from apps.accounts.models import User, UserActivityLog, UserSettings
from apps.notifications.models import Notification
from apps.therapists.models import Therapist, TherapyPaymentTransaction, TherapySession
from apps.therapists.payments import get_or_create_therapist_wallet, normalize_kenyan_phone
from apps.wellness.models import MoodEntry
from apps.community.models import CommunityPost, ChatBlacklist
from .forms import CrisisResourceForm, TeamMemberForm
from .models import (
    SystemSetting,
    ContentModeration,
    CrisisAlert,
    CrisisResource,
    CrisisResponse,
    TeamMember,
    ContactMessage,
)
from .platform_settings import MOTIVATION_TYPES, get_platform_settings

SAFE_ADMIN_LOG_ACTIONS = (
    'login',
    'logout',
    'register',
    'therapist_application',
    'admin_approve_therapist',
    'admin_reject_therapist',
    'admin_add_therapist',
    'admin_role_change',
    'admin_suspend_user',
    'admin_activate_user',
    'admin_unblock_user',
    'admin_delete_user',
    'admin_settings_change',
    'password_change',
)

def is_admin_check(user):
    return user.is_authenticated and (user.is_admin_user or user.is_superuser or user.is_staff)

@user_passes_test(is_admin_check, login_url='/auth/login/')
def admin_dashboard_view(request):
    total_users = User.objects.count()
    total_therapists = Therapist.objects.filter(is_active=True).count()
    total_moods = MoodEntry.objects.count()
    total_posts = CommunityPost.objects.count()
    active_alerts = CrisisAlert.objects.filter(is_active=True).count()
    pending_flags = ContentModeration.objects.filter(status='pending').count()
    active_suspensions = ChatBlacklist.objects.filter(is_active=True).count()
    total_bookings = TherapySession.objects.count()

    revenue_agg = TherapyPaymentTransaction.objects.filter(status='completed').aggregate(
        gross_total=Sum('gross_amount'),
        platform_fee_total=Sum('platform_fee_amount'),
        therapist_net_total=Sum('therapist_net_amount'),
    )

    stats = {
        'total_users': total_users,
        'total_therapists': total_therapists,
        'total_moods': total_moods,
        'total_posts': total_posts,
        'active_alerts': active_alerts,
        'pending_flags': pending_flags,
        'active_suspensions': active_suspensions,
        'total_bookings': total_bookings,
        'gross_revenue': revenue_agg['gross_total'] or 0,
        'platform_fee_revenue': revenue_agg['platform_fee_total'] or 0,
        'therapist_earnings': revenue_agg['therapist_net_total'] or 0,
    }

    recent_users = User.objects.order_by('-date_joined')[:6]
    recent_logs = (
        UserActivityLog.objects
        .filter(action__in=SAFE_ADMIN_LOG_ACTIONS)
        .select_related('user')
        .order_by('-created_at')[:6]
    )

    return render(request, 'administration/admin_dashboard.html', {
        'stats': stats,
        'recent_users': recent_users,
        'recent_logs': recent_logs,
    })


@user_passes_test(is_admin_check, login_url='/auth/login/')
def admin_revenue_view(request):
    completed_tx = TherapyPaymentTransaction.objects.filter(status='completed').order_by('-created_at')
    totals = completed_tx.aggregate(
        gross_total=Sum('gross_amount'),
        platform_fee_total=Sum('platform_fee_amount'),
    )
    return render(request, 'administration/admin_revenue.html', {
        'platform_fee_total': totals['platform_fee_total'] or 0,
        'gross_total': totals['gross_total'] or 0,
        'tx_count': completed_tx.count(),
        'transactions': completed_tx[:50],
    })


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def update_user_role_view(request, user_id):
    target_user = get_object_or_404(User, id=user_id)
    new_role = request.POST.get('role', '').strip()
    if new_role not in ('user', 'therapist', 'admin'):
        messages.error(request, 'Invalid role selected.')
        return redirect('administration:users')
    if target_user == request.user and new_role != 'admin':
        messages.error(request, 'You cannot remove your own admin role.')
        return redirect('administration:users')

    target_user.role = new_role
    if new_role == 'admin':
        target_user.is_staff = True
    target_user.save(update_fields=['role', 'is_staff'])
    UserActivityLog.objects.create(
        user=target_user,
        action='admin_role_change',
        details=f'Role set to {new_role} by {request.user.username}',
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    messages.success(request, f"Updated @{target_user.username}'s role to {new_role.title()}.")
    return redirect('administration:users')


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def broadcast_notification_view(request):
    title = request.POST.get('title', '').strip()
    message_text = request.POST.get('message', '').strip()
    link = request.POST.get('link', '').strip() or '/notifications/'
    if not title or not message_text:
        messages.error(request, 'Provide both a notification title and message.')
        return redirect('administration:dashboard')

    Notification.objects.create(
        user=None,
        is_global=True,
        type='system',
        title=title[:255],
        message=message_text,
        link=link[:500],
        created_by=request.user,
    )
    messages.success(request, f'Broadcast notification "{title[:50]}" sent to all users.')
    return redirect('administration:dashboard')

@user_passes_test(is_admin_check, login_url='/auth/login/')
def admin_users_view(request):
    query = request.GET.get('q', '').strip()
    role_filter = request.GET.get('role', '')
    
    users = User.objects.all().order_by('-date_joined')
    if query:
        users = users.filter(Q(username__icontains=query) | Q(email__icontains=query) | Q(full_name__icontains=query))
    if role_filter:
        users = users.filter(role=role_filter)
        
    pending_therapists = Therapist.objects.filter(
        Q(is_verified=False) | Q(user__is_active=False)
    ).select_related('user').order_by('-created_at')

    active_ban_user_ids = set(
        ChatBlacklist.objects.filter(is_active=True).values_list('user_id', flat=True)
    )
    newly_created_therapist = request.session.pop('newly_created_therapist', None)

    return render(request, 'administration/admin_users.html', {
        'users': users[:50],
        'pending_therapists': pending_therapists,
        'active_ban_user_ids': active_ban_user_ids,
        'newly_created_therapist': newly_created_therapist,
        'query': query,
        'role_filter': role_filter,
    })


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def approve_therapist_view(request, therapist_id):
    therapist = get_object_or_404(Therapist.objects.select_related('user'), id=therapist_id)
    therapist.is_verified = True
    therapist.is_active = True
    therapist.save(update_fields=['is_verified', 'is_active'])
    if therapist.user:
        therapist.user.is_active = True
        therapist.user.role = 'therapist'
        therapist.user.save(update_fields=['is_active', 'role'])
        Notification.objects.create(
            user=therapist.user,
            type='system',
            title='Therapist Application Approved — Ready to Sign In',
            message=(
                f'Congratulations {therapist.name}! Your credentials have been verified and certified by Zenalyze Admin. '
                'Please sign in via the Therapist Portal (/auth/login/?role=therapist) to manage your schedule, notifications, and earnings.'
            ),
            link='/auth/login/?role=therapist',
            created_by=request.user,
        )
        UserActivityLog.objects.create(
            user=therapist.user,
            action='admin_approve_therapist',
            details=f'Approved & certified by {request.user.username}',
            ip_address=request.META.get('REMOTE_ADDR'),
        )
    messages.success(request, f'{therapist.name} has been verified, certified, and activated as a Zenalyze therapist.')
    return redirect('administration:users')


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def reject_therapist_view(request, therapist_id):
    therapist = get_object_or_404(Therapist.objects.select_related('user'), id=therapist_id)
    therapist.is_verified = False
    therapist.is_active = False
    therapist.save(update_fields=['is_verified', 'is_active'])
    if therapist.user:
        therapist.user.is_active = False
        therapist.user.save(update_fields=['is_active'])
        UserActivityLog.objects.create(
            user=therapist.user,
            action='admin_reject_therapist',
            details=f'Rejected by {request.user.username}',
            ip_address=request.META.get('REMOTE_ADDR'),
        )
    messages.info(request, f'Therapist application for {therapist.name} was rejected and remains inactive.')
    return redirect('administration:users')


def _send_therapist_credentials_email(request, *, email, username, full_name, temp_password):
    """Send temporary login credentials to a newly added therapist via Supabase or SMTP."""
    login_url = request.build_absolute_uri('/auth/login/?role=therapist')
    subject = 'Welcome to Zenalyze Therapist Portal — Your Temporary Login Credentials'
    body = (
        f'Hello {full_name},\n\n'
        'Your certified therapist account on Zenalyze has been created by an administrator.\n\n'
        f'Registered Email: {email}\n'
        f'Username: {username}\n'
        f'Temporary Password: {temp_password}\n'
        f'Therapist Portal Sign In: {login_url}\n\n'
        'For your security, you will be prompted to set a new personal password on your first sign-in.\n'
    )

    supabase_url = getattr(settings, 'SUPABASE_URL', '').rstrip('/')
    service_key = (
        os.environ.get('SUPABASE_SERVICE_ROLE_KEY')
        or os.environ.get('SUPABASE_SECRET_KEY')
        or os.environ.get('SUPABASE_SERVICE_KEY')
        or ''
    ).strip()

    # 1. Try Supabase Edge Function if configured, otherwise Supabase Auth Invite
    if supabase_url and service_key:
        fn_name = os.environ.get('SUPABASE_EMAIL_FUNCTION', '').strip()
        headers = {
            'apikey': service_key,
            'Authorization': f'Bearer {service_key}',
            'Content-Type': 'application/json',
        }
        try:
            if fn_name:
                resp = http_requests.post(
                    f'{supabase_url}/functions/v1/{fn_name}',
                    headers=headers,
                    json={
                        'to': email,
                        'email': email,
                        'username': username,
                        'full_name': full_name,
                        'temporary_password': temp_password,
                        'login_url': login_url,
                        'subject': subject,
                        'text': body,
                    },
                    timeout=10,
                )
            else:
                resp = http_requests.post(
                    f'{supabase_url}/auth/v1/invite',
                    headers=headers,
                    json={
                        'email': email,
                        'data': {
                            'username': username,
                            'full_name': full_name,
                            'temporary_password': temp_password,
                            'login_url': login_url,
                        },
                        'redirect_to': login_url,
                    },
                    timeout=10,
                )
            if 200 <= resp.status_code < 300:
                return True, 'Supabase'
        except http_requests.RequestException:
            pass

    # 2. Fallback to Django SMTP (when EMAIL_HOST is configured or in test mode)
    if getattr(settings, 'EMAIL_HOST', '') or 'locmem' in getattr(settings, 'EMAIL_BACKEND', ''):
        try:
            sent_count = send_mail(
                subject=subject,
                message=body,
                from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@zenalyze.app'),
                recipient_list=[email],
                fail_silently=False,
            )
            if sent_count:
                return True, 'email'
        except Exception:
            pass

    return False, None


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def admin_add_therapist_view(request):
    full_name = request.POST.get('full_name', '').strip()
    username = request.POST.get('username', '').strip()
    email = request.POST.get('email', '').strip().lower()
    specialization = request.POST.get('specialization', '').strip() or 'General Mental Wellness'
    credentials = request.POST.get('credentials', '').strip() or 'Verified by Zenalyze Admin'
    payout_phone = request.POST.get('payout_phone', '').strip()
    professional_type = request.POST.get('professional_type', '').strip()
    if not professional_type:
        professional_type = 'paid_therapist' if request.POST.get('consultation_fee') else 'school_counsellor'
    if professional_type not in ('school_counsellor', 'volunteer_counsellor', 'paid_therapist'):
        messages.error(request, 'Choose School Counsellor, Volunteer Counsellor, or Paid Therapist.')
        return redirect('administration:users')
    languages = request.POST.get('languages', '').strip() or 'English, Swahili'
    bio = request.POST.get('bio', '').strip() or 'Certified mental wellness specialist on Zenalyze.'

    try:
        experience_years = max(0, int(request.POST.get('experience_years', 2) or 2))
    except (TypeError, ValueError):
        experience_years = 2

    from decimal import Decimal, InvalidOperation
    consultation_fee = Decimal('0.00')
    if professional_type == 'paid_therapist':
        try:
            consultation_fee = Decimal((request.POST.get('consultation_fee') or '').strip())
        except (InvalidOperation, ValueError):
            messages.error(request, 'Enter a valid session fee for a paid therapist.')
            return redirect('administration:users')
        if (
            not consultation_fee.is_finite()
            or consultation_fee <= Decimal('0.00')
            or consultation_fee > Decimal('99999999.99')
        ):
            messages.error(
                request,
                'Paid therapist fees must be greater than zero and no more than KES 99,999,999.99.',
            )
            return redirect('administration:users')
        consultation_fee = consultation_fee.quantize(Decimal('0.01'))
    elif professional_type in ('school_counsellor', 'volunteer_counsellor'):
        payout_phone = ''

    if not full_name or not username or not email:
        messages.error(request, 'Full name, username, and email are required to add a therapist.')
        return redirect('administration:users')
    if User.objects.filter(username=username).exists():
        messages.error(request, f'Username "{username}" is already taken.')
        return redirect('administration:users')
    if User.objects.filter(email=email).exists():
        messages.error(request, f'Email "{email}" is already registered.')
        return redirect('administration:users')

    temp_password = get_random_string(
        10,
        allowed_chars='abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789',
    )
    with transaction.atomic():
        user = User.objects.create_user(
            username=username,
            email=email,
            password=temp_password,
            full_name=full_name,
            role='therapist',
            is_active=True,
            must_change_password=True,
        )
        UserSettings.objects.create(user=user, theme='light')
        therapist = Therapist.objects.create(
            user=user,
            name=full_name,
            specialization=specialization[:255],
            credentials=credentials,
            experience_years=experience_years,
            bio=bio,
            email=email,
            phone=normalize_kenyan_phone(payout_phone) or payout_phone[:50],
            languages_spoken=languages[:255],
            consultation_fee=consultation_fee,
            professional_type=professional_type,
            is_verified=True,
            is_active=True,
        )
        if therapist.is_paid_professional:
            wallet = get_or_create_therapist_wallet(therapist)
        if therapist.is_paid_professional and payout_phone:
            wallet.payout_phone = normalize_kenyan_phone(payout_phone) or payout_phone[:30]
            wallet.save(update_fields=['payout_phone'])
        Notification.objects.create(
            user=user,
            type='system',
            title='Welcome to the Zenalyze Professional Network',
            message=f'Your verified {therapist.get_professional_type_display().lower()} account has been created by Zenalyze Admin. Please sign in and set your personal password.',
            link='/auth/change-password-required/',
            created_by=request.user,
        )
        UserActivityLog.objects.create(
            user=user,
            action='admin_add_therapist',
            details=f'Added as {therapist.get_professional_type_display()} by {request.user.username}',
            ip_address=request.META.get('REMOTE_ADDR'),
        )

    email_sent, delivery_channel = _send_therapist_credentials_email(
        request,
        email=email,
        username=username,
        full_name=full_name,
        temp_password=temp_password,
    )
    request.session['newly_created_therapist'] = {
        'full_name': full_name,
        'username': username,
        'email': email,
        'professional_type': therapist.get_professional_type_display(),
        'temp_password': temp_password,
        'email_sent': email_sent,
        'delivery_channel': delivery_channel,
    }
    messages.success(
        request,
        f'{therapist.get_professional_type_display()} "{full_name}" added and verified. Copy their temporary login credentials below.',
    )
    return redirect('administration:users')


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def toggle_user_status_view(request, user_id):
    u = get_object_or_404(User, id=user_id)
    if u == request.user:
        messages.error(request, 'You cannot deactivate your own admin account.')
        return redirect('administration:users')
    u.is_active = not u.is_active
    u.save(update_fields=['is_active'])
    UserActivityLog.objects.create(
        user=u,
        action='admin_activate_user' if u.is_active else 'admin_suspend_user',
        details=f"Account {'activated' if u.is_active else 'deactivated'} by {request.user.username}",
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    messages.success(request, f"User @{u.username} status updated to {'Active' if u.is_active else 'Deactivated'}.")
    return redirect('administration:users')


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def suspend_user_view(request, user_id):
    u = get_object_or_404(User, id=user_id)
    if u == request.user:
        messages.error(request, 'You cannot suspend your own admin account.')
        return redirect('administration:users')
    reason = request.POST.get('reason', 'Suspended by platform administrator.').strip()
    u.is_active = False
    u.save(update_fields=['is_active'])
    ChatBlacklist.objects.update_or_create(
        user=u,
        defaults={
            'is_active': True,
            'is_permanent': True,
            'reason': reason[:500],
            'reviewed_by': request.user,
            'reviewed_at': timezone.now(),
        },
    )
    UserActivityLog.objects.create(
        user=u,
        action='admin_suspend_user',
        details=f'Account suspended by {request.user.username}',
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    messages.warning(request, f'User @{u.username} has been suspended and blocked.')
    return redirect('administration:users')


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def unsuspend_user_view(request, user_id):
    u = get_object_or_404(User, id=user_id)
    u.is_active = True
    u.save(update_fields=['is_active'])
    ChatBlacklist.objects.filter(user=u, is_active=True).update(
        is_active=False,
        is_permanent=False,
        suspended_until=None,
        offense_count=0,
        reviewed_by=request.user,
        reviewed_at=timezone.now(),
        admin_notes=f'Unsuspended & unblocked by {request.user.username}',
    )
    UserActivityLog.objects.create(
        user=u,
        action='admin_unblock_user',
        details=f'Account unsuspended and unblocked by {request.user.username}',
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    messages.success(request, f'User @{u.username} has been unsuspended and unblocked.')
    return redirect('administration:users')


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def delete_user_view(request, user_id):
    u = get_object_or_404(User, id=user_id)
    if u == request.user:
        messages.error(request, 'You cannot delete your own admin account.')
        return redirect('administration:users')
    if u.is_superuser and not request.user.is_superuser:
        messages.error(request, 'Only a superuser can remove another superuser account.')
        return redirect('administration:users')
    username_copy = u.username
    UserActivityLog.objects.create(
        user=request.user,
        action='admin_delete_user',
        details=f'Removed account @{username_copy} (ID {u.id})',
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    u.delete()
    messages.success(request, f'User @{username_copy} has been permanently removed from the platform.')
    return redirect('administration:users')


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def execute_user_action_view(request, user_id):
    action = request.POST.get('user_action', '').strip().lower()
    if action == 'activate':
        u = get_object_or_404(User, id=user_id)
        if not u.is_active:
            u.is_active = True
            u.save(update_fields=['is_active'])
            UserActivityLog.objects.create(
                user=u,
                action='admin_activate_user',
                details=f'Account activated by {request.user.username}',
                ip_address=request.META.get('REMOTE_ADDR'),
            )
        messages.success(request, f'User @{u.username} activated.')
        return redirect('administration:users')
    if action == 'deactivate':
        u = get_object_or_404(User, id=user_id)
        if u == request.user:
            messages.error(request, 'You cannot deactivate your own admin account.')
            return redirect('administration:users')
        u.is_active = False
        u.save(update_fields=['is_active'])
        UserActivityLog.objects.create(
            user=u,
            action='admin_suspend_user',
            details=f'Account deactivated by {request.user.username}',
            ip_address=request.META.get('REMOTE_ADDR'),
        )
        messages.warning(request, f'User @{u.username} deactivated.')
        return redirect('administration:users')
    if action in ('suspend', 'block'):
        return suspend_user_view(request, user_id)
    if action in ('unsuspend', 'unblock'):
        return unsuspend_user_view(request, user_id)
    if action == 'remove':
        return delete_user_view(request, user_id)

    messages.error(request, 'Please choose a valid user action to execute.')
    return redirect('administration:users')

@user_passes_test(is_admin_check, login_url='/auth/login/')
def admin_moderation_view(request):
    from apps.community.models import ChatBlacklist
    flagged = ContentModeration.objects.filter(status='pending').select_related('reported_by').order_by('-created_at')[:100]
    suspensions = ChatBlacklist.objects.filter(is_active=True).select_related('user').order_by('-blacklisted_at')
    return render(request, 'administration/admin_moderation.html', {
        'flagged_items': flagged,
        'suspensions': suspensions,
    })


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def unblock_suspension_view(request, suspension_id):
    from apps.community.models import ChatBlacklist
    suspension = get_object_or_404(ChatBlacklist, id=suspension_id)
    suspension.is_active = False
    suspension.is_permanent = False
    suspension.suspended_until = None
    suspension.offense_count = 0
    suspension.reviewed_by = request.user
    suspension.reviewed_at = timezone.now()
    suspension.admin_notes = request.POST.get('admin_notes', 'Reviewed and unblocked by administrator.').strip()
    suspension.save()

    UserActivityLog.objects.create(
        user=suspension.user,
        action='admin_unblock_user',
        details=f'Platform suspension lifted by {request.user.username}',
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    messages.success(request, f"User @{suspension.user.username} has been unblocked and restored to the platform.")
    return redirect('administration:moderation')

@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def review_moderation_view(request, item_id, action):
    item = get_object_or_404(ContentModeration, id=item_id)
    if action == 'approve':
        if item.content_type == 'post':
            post = get_object_or_404(CommunityPost, id=item.content_id)
            if post.media_items.exclude(media_asset__processing_status='ready').exists():
                messages.error(request, 'This post cannot be approved until all media processing is complete.')
                return redirect('administration:moderation')
            if post.moderation_status == 'pending':
                post.moderation_status = 'visible'
                post.save(update_fields=['moderation_status'])
        item.status = 'approved'
    elif action == 'reject':
        item.status = 'rejected'
        if item.content_type == 'post':
            CommunityPost.objects.filter(id=item.content_id).update(status='hidden', moderation_status='removed')
    else:
        messages.error(request, 'Unknown moderation action.')
        return redirect('administration:moderation')
    item.moderated_by = request.user
    item.moderated_at = timezone.now()
    item.save()
    messages.success(request, f"Flagged item #{item.id} has been marked as {item.status}.")
    return redirect('administration:moderation')

@user_passes_test(is_admin_check, login_url='/auth/login/')
def admin_crisis_alerts_view(request):
    alerts = CrisisAlert.objects.all().order_by('-created_at')
    resources = CrisisResource.objects.filter(is_active=True).order_by('-priority')
    return render(request, 'administration/admin_crisis_alerts.html', {
        'alerts': alerts,
        'resources': resources,
    })

@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def create_crisis_alert_view(request):
    title = request.POST.get('title', '').strip()
    message = request.POST.get('message', '').strip()
    severity = request.POST.get('severity', 'medium')
    
    if title and message:
        CrisisAlert.objects.create(
            title=title,
            message=message,
            severity=severity,
            created_by=request.user,
            is_active=True
        )
        messages.success(request, "Crisis broadcast alert dispatched successfully.")
    return redirect('administration:crisis_alerts')

@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def toggle_crisis_alert_view(request, alert_id):
    alert = get_object_or_404(CrisisAlert, id=alert_id)
    alert.is_active = not alert.is_active
    alert.save(update_fields=['is_active'])
    return redirect('administration:crisis_alerts')

@user_passes_test(is_admin_check, login_url='/auth/login/')
def admin_settings_view(request):
    if request.method == 'POST':
        site_name = request.POST.get('site_name', '').strip()
        contact_email = request.POST.get('contact_email', '').strip()
        default_motivation = request.POST.get('default_motivation', '').strip()
        allow_registrations = request.POST.get('allow_registrations') == 'on'

        errors = []
        if not site_name:
            errors.append('Provide a platform name.')
        if len(site_name) > 100:
            errors.append('The platform name must be 100 characters or fewer.')
        try:
            validate_email(contact_email)
        except ValidationError:
            errors.append('Provide a valid support email address.')
        if default_motivation not in MOTIVATION_TYPES:
            errors.append('Choose a valid daily motivation category.')

        if errors:
            for error in errors:
                messages.error(request, error)
        else:
            with transaction.atomic():
                for key, value in (
                    ('site_name', site_name),
                    ('contact_email', contact_email),
                    ('allow_registrations', '1' if allow_registrations else '0'),
                    ('default_motivation', default_motivation),
                ):
                    SystemSetting.objects.update_or_create(
                        setting_key=key,
                        defaults={'setting_value': value},
                    )
                UserActivityLog.objects.create(
                    user=request.user,
                    action='admin_settings_change',
                    details='Updated platform name, support email, registration availability, or motivation category.',
                    ip_address=request.META.get('REMOTE_ADDR'),
                )
            messages.success(request, 'Platform settings saved successfully.')
            return redirect('administration:settings')

    return render(request, 'administration/admin_settings.html', {
        'settings': get_platform_settings(),
        'motivation_types': (
            ('affirmation', 'Affirmation'),
            ('mindfulness', 'Mindfulness'),
            ('tip', 'Daily Habit Tip'),
        ),
    })


@user_passes_test(is_admin_check, login_url='/auth/login/')
def admin_contact_messages_view(request):
    query = request.GET.get('q', '').strip()[:100]
    status_filter = request.GET.get('status', '').strip()
    contact_messages = ContactMessage.objects.all()
    if query:
        contact_messages = contact_messages.filter(
            Q(name__icontains=query)
            | Q(email__icontains=query)
            | Q(subject__icontains=query)
            | Q(message__icontains=query)
        )
    valid_statuses = dict(ContactMessage.STATUS_CHOICES)
    if status_filter in valid_statuses:
        contact_messages = contact_messages.filter(status=status_filter)
    else:
        status_filter = ''

    page_obj = Paginator(contact_messages.order_by('-created_at'), 25).get_page(
        request.GET.get('page')
    )
    return render(request, 'administration/admin_contact_messages.html', {
        'page_obj': page_obj,
        'query': query,
        'status_filter': status_filter,
        'status_choices': ContactMessage.STATUS_CHOICES,
    })


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def update_contact_message_status_view(request, message_id):
    contact_message = get_object_or_404(ContactMessage, pk=message_id)
    status = request.POST.get('status', '').strip()
    if status not in dict(ContactMessage.STATUS_CHOICES):
        messages.error(request, 'Choose a valid contact message status.')
    else:
        contact_message.status = status
        contact_message.save(update_fields=['status'])
        messages.success(request, 'Contact message status updated.')
    return redirect('administration:contact_messages')


@user_passes_test(is_admin_check, login_url='/auth/login/')
def admin_crisis_resources_view(request, resource_id=None):
    resource = (
        get_object_or_404(CrisisResource, pk=resource_id)
        if resource_id is not None
        else None
    )
    if request.method == 'POST':
        form = CrisisResourceForm(request.POST, instance=resource)
        if form.is_valid():
            form.save()
            messages.success(
                request,
                'Crisis resource updated.' if resource else 'Crisis resource created.',
            )
            return redirect('administration:crisis_resources')
    else:
        form = CrisisResourceForm(instance=resource)

    return render(request, 'administration/admin_crisis_resources.html', {
        'form': form,
        'resources': CrisisResource.objects.all().order_by('-priority', 'resource_name'),
        'editing_resource': resource,
    })


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def toggle_crisis_resource_view(request, resource_id):
    resource = get_object_or_404(CrisisResource, pk=resource_id)
    resource.is_active = not resource.is_active
    resource.save(update_fields=['is_active'])
    messages.success(
        request,
        f'{resource.resource_name} is now {"active" if resource.is_active else "inactive"}.',
    )
    return redirect('administration:crisis_resources')


@user_passes_test(is_admin_check, login_url='/auth/login/')
def admin_team_members_view(request, member_id=None):
    member = (
        get_object_or_404(TeamMember, pk=member_id)
        if member_id is not None
        else None
    )
    if request.method == 'POST':
        form = TeamMemberForm(request.POST, instance=member)
        if form.is_valid():
            form.save()
            messages.success(
                request,
                'Team member updated.' if member else 'Team member created.',
            )
            return redirect('administration:team_members')
    else:
        form = TeamMemberForm(instance=member)

    return render(request, 'administration/admin_team_members.html', {
        'form': form,
        'team_members': TeamMember.objects.all().order_by('display_order', 'full_name'),
        'editing_member': member,
    })


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def toggle_team_member_status_view(request, member_id):
    member = get_object_or_404(TeamMember, pk=member_id)
    member.status = 'inactive' if member.status == 'active' else 'active'
    member.save(update_fields=['status'])
    messages.success(
        request,
        f'{member.full_name} is now {member.status}.',
    )
    return redirect('administration:team_members')


@user_passes_test(is_admin_check, login_url='/auth/login/')
def admin_crisis_responses_view(request):
    query = request.GET.get('q', '').strip()[:100]
    status_filter = request.GET.get('status', '').strip()
    responses = CrisisResponse.objects.select_related('alert', 'user')
    if query:
        responses = responses.filter(
            Q(alert__title__icontains=query)
            | Q(user__username__icontains=query)
            | Q(response_text__icontains=query)
        )
    valid_statuses = {'received', 'reviewed', 'resolved'}
    if status_filter in valid_statuses:
        responses = responses.filter(status=status_filter)
    else:
        status_filter = ''

    page_obj = Paginator(responses.order_by('-created_at'), 25).get_page(
        request.GET.get('page')
    )
    return render(request, 'administration/admin_crisis_responses.html', {
        'page_obj': page_obj,
        'query': query,
        'status_filter': status_filter,
        'status_choices': (
            ('received', 'Received'),
            ('reviewed', 'Reviewed'),
            ('resolved', 'Resolved'),
        ),
    })


@user_passes_test(is_admin_check, login_url='/auth/login/')
@require_POST
def update_crisis_response_status_view(request, response_id):
    response = get_object_or_404(CrisisResponse, pk=response_id)
    status = request.POST.get('status', '').strip()
    if status not in {'received', 'reviewed', 'resolved'}:
        messages.error(request, 'Choose a valid crisis response status.')
    else:
        response.status = status
        response.save(update_fields=['status'])
        messages.success(request, 'Crisis response status updated.')
    return redirect('administration:crisis_responses')

@user_passes_test(is_admin_check, login_url='/auth/login/')
def admin_logs_view(request):
    logs = (
        UserActivityLog.objects
        .filter(action__in=SAFE_ADMIN_LOG_ACTIONS)
        .select_related('user')
        .order_by('-created_at')[:100]
    )
    return render(request, 'administration/admin_logs.html', {'logs': logs})
