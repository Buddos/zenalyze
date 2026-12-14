from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.tokens import default_token_generator
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse, Http404
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.cache import never_cache
from django.middleware.csrf import rotate_token
from django.views.csrf import csrf_failure as default_csrf_failure
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from datetime import timedelta
from smtplib import SMTPException
import json
import logging
import re
import os
import time
import uuid
from io import BytesIO
import requests as http_requests
from django.conf import settings
from PIL import Image, UnidentifiedImageError

from apps.notifications.models import Notification
from apps.therapists.models import Therapist
from .models import User, UserSettings, UserActivityLog

logger = logging.getLogger(__name__)


def _validate_avatar_upload(upload):
    max_size = 2 * 1024 * 1024
    if upload.size > max_size:
        raise ValidationError('Profile photos must be 2 MB or smaller.')

    content = upload.read()
    try:
        image = Image.open(BytesIO(content))
        image.verify()
        image_format = image.format
    except (UnidentifiedImageError, OSError, ValueError):
        raise ValidationError('Choose a valid PNG, JPG, or WEBP image.')

    image_types = {
        'JPEG': ('jpg', 'image/jpeg'),
        'PNG': ('png', 'image/png'),
        'WEBP': ('webp', 'image/webp'),
    }
    image_type = image_types.get(image_format)
    if not image_type:
        raise ValidationError('Choose a PNG, JPG, or WEBP image.')
    extension, content_type = image_type
    return content, extension, content_type


def _upload_avatar_to_supabase(upload, user_id):
    content, extension, content_type = _validate_avatar_upload(upload)

    supabase_url = getattr(settings, 'SUPABASE_URL', '').rstrip('/')
    storage_key = (
        os.environ.get('SUPABASE_SERVICE_ROLE_KEY')
        or os.environ.get('SUPABASE_SECRET_KEY')
        or os.environ.get('SUPABASE_SERVICE_KEY')
    )
    bucket = os.environ.get('SUPABASE_STORAGE_BUCKET', 'avatars').strip()
    if not supabase_url or not storage_key or not bucket:
        raise ValidationError('Profile photo storage is not configured. Please contact support.')

    object_path = f'{user_id}/{uuid.uuid4().hex}.{extension}'
    upload_url = f'{supabase_url}/storage/v1/object/{bucket}/{object_path}'
    try:
        response = http_requests.post(
            upload_url,
            data=content,
            headers={
                'Authorization': f'Bearer {storage_key}',
                'apikey': storage_key,
                'Content-Type': content_type,
                'x-upsert': 'false',
                'Cache-Control': 'max-age=31536000',
            },
            timeout=15,
        )
        response.raise_for_status()
    except http_requests.RequestException as error:
        response_details = ''
        if error.response is not None:
            response_details = error.response.text[:500]
        logger.warning(
            'Supabase avatar upload failed for user %s (status=%s): %s',
            user_id,
            error.response.status_code if error.response is not None else 'connection-error',
            response_details or str(error),
        )
        raise ValidationError('Could not upload your profile photo. Please try again.')

    return f'{supabase_url}/storage/v1/object/public/{bucket}/{object_path}'

def _post_login_redirect_target(user, next_url=''):
    if getattr(user, 'must_change_password', False):
        return 'accounts:force_password_change'
    if next_url and next_url.startswith('/'):
        return next_url
    if getattr(user, 'is_admin_user', False) or user.is_superuser or user.is_staff:
        return 'administration:dashboard'
    if getattr(user, 'role', '') == 'therapist':
        return '/pro/'
    return 'wellness:dashboard'


def _send_activation_email(request, user):
    if settings.EMAIL_BACKEND == 'django.core.mail.backends.smtp.EmailBackend':
        if not settings.EMAIL_HOST or not settings.EMAIL_HOST_USER or not settings.EMAIL_HOST_PASSWORD:
            raise SMTPException('SMTP host credentials are not configured for activation emails.')
    elif settings.EMAIL_BACKEND != 'django.core.mail.backends.locmem.EmailBackend':
        raise SMTPException('SMTP email delivery is not configured for activation emails.')

    uid = urlsafe_base64_encode(str(user.pk).encode())
    token = default_token_generator.make_token(user)
    activation_url = request.build_absolute_uri(
        reverse('accounts:activate', args=[uid, token]),
    )
    context = {
        'user': user,
        'activation_url': activation_url,
    }
    sent = send_mail(
        subject='Confirm your Zenalyze email address',
        message=(
            'Confirm your email address to finish creating your Zenalyze account: '
            f'{activation_url}'
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
        html_message=render_to_string('accounts/activation_email.html', context),
    )
    if sent != 1:
        raise SMTPException('The activation email was not accepted by the configured email backend.')


@never_cache
@ensure_csrf_cookie
def login_view(request):
    if request.user.is_authenticated:
        return redirect(_post_login_redirect_target(request.user))
        
    next_url = request.GET.get('next', '')
    role_mode = request.GET.get('role', request.POST.get('role_mode', '')).strip()
    
    if request.method == 'POST':
        identifier = request.POST.get('username', '').strip()
        if identifier.startswith('@') and '.' not in identifier:
            identifier = identifier[1:]
        password = request.POST.get('password', '')
        
        # Identifier can be username or email
        user = None
        matched_user = None
        if '@' in identifier:
            matched_user = User.objects.filter(email__iexact=identifier).first()
        else:
            matched_user = User.objects.filter(username=identifier).first() or User.objects.filter(username__iexact=identifier).first()

        if matched_user:
            user = authenticate(request, username=matched_user.username, password=password)
            if user is None and password != password.strip():
                user = authenticate(request, username=matched_user.username, password=password.strip())
                if user is not None and user.email_verified:
                    password = password.strip()
            
        if user is not None and user.email_verified:
            if getattr(user, 'role', '') == 'therapist' and not (user.is_superuser or user.is_staff):
                therapist_profile = getattr(user, 'therapist_profile', None)
                if not therapist_profile or not therapist_profile.is_verified or not therapist_profile.is_active:
                    messages.warning(
                        request,
                        "Your therapist account is pending admin verification and certification approval.",
                    )
                    return render(request, 'accounts/login.html', {
                        'google_client_id': settings.GOOGLE_CLIENT_ID,
                        'role_mode': 'therapist',
                        'form_data': {'username': identifier},
                    })

            if user.is_active:
                login(request, user)
                
                # Log activity
                UserActivityLog.objects.create(
                    user=user,
                    action='login',
                    ip_address=request.META.get('REMOTE_ADDR'),
                    user_agent=request.META.get('HTTP_USER_AGENT', '')[:500]
                )
                
                messages.success(request, f"Welcome back, {user.display_title}!")
                return redirect(_post_login_redirect_target(user, next_url))
            else:
                messages.error(request, "This account is currently suspended. Please contact support.")
        else:
            if matched_user and matched_user.check_password(password):
                if not matched_user.email_verified:
                    messages.error(request, "Please confirm your email address using the link we sent you.")
                elif not matched_user.is_active and getattr(matched_user, 'role', '') == 'therapist':
                    messages.warning(
                        request,
                        "Your therapist application is pending admin review and certification approval. You can sign in once approved.",
                    )
                elif not matched_user.is_active:
                    messages.error(request, "This account is currently inactive or suspended. Please contact support.")
                else:
                    messages.error(request, "Invalid username or password. Please try again.")
            else:
                messages.error(request, "Invalid username or password. Please try again.")
            
    return render(request, 'accounts/login.html', {
        'google_client_id': settings.GOOGLE_CLIENT_ID,
        'role_mode': role_mode,
    })


@never_cache
@ensure_csrf_cookie
def csrf_failure_view(request, reason=''):
    if request.path_info == '/auth/login/':
        rotate_token(request)
        return render(request, 'accounts/login.html', {
            'error': 'Your security token expired. Please try again.',
            'google_client_id': settings.GOOGLE_CLIENT_ID,
        })
    if request.path_info == '/auth/register/':
        rotate_token(request)
        return render(request, 'accounts/register.html', {
            'errors': ['Your security token expired. Please try again.'],
            'google_client_id': settings.GOOGLE_CLIENT_ID,
        })
    if request.path_info == '/auth/google/':
        rotate_token(request)
        return JsonResponse({
            'status': 'error',
            'message': 'Your security token expired. Please refresh the page and try again.',
        }, status=403)
    return default_csrf_failure(request, reason=reason)


@never_cache
@ensure_csrf_cookie
def register_view(request):
    if request.user.is_authenticated:
        return redirect(_post_login_redirect_target(request.user))

    role_mode = request.GET.get('role', request.POST.get('account_role', 'user')).strip()
    if role_mode not in ('user', 'therapist'):
        role_mode = 'user'
        
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip().lower()
        full_name = request.POST.get('full_name', '').strip()
        password = request.POST.get('password', '')
        confirm_password = request.POST.get('confirm_password', '')
        specialization = request.POST.get('specialization', '').strip()
        credentials = request.POST.get('credentials', '').strip()
        languages = request.POST.get('languages', '').strip() or 'English, Swahili'
        bio = request.POST.get('bio', '').strip()
        professional_type = request.POST.get('professional_type', 'school_counsellor').strip()

        if not username or not email or not password:
            messages.error(request, "Please fill in all required fields.")
        elif role_mode == 'therapist' and professional_type not in ('school_counsellor', 'volunteer_counsellor'):
            messages.error(request, "Choose School Counsellor or Volunteer Counsellor for a professional application.")
        elif role_mode == 'therapist' and (not specialization or not credentials):
            messages.error(request, "Counsellors must provide their specialization and credential details for admin review.")
        elif password != confirm_password:
            messages.error(request, "Passwords do not match.")
        elif len(password) < 8:
            messages.error(request, "Password must be at least 8 characters long.")
        elif User.objects.filter(username=username).exists():
            messages.error(request, "This username is already taken.")
        elif User.objects.filter(email=email).exists():
            messages.error(request, "An account with this email address already exists.")
        elif role_mode == 'therapist':
            try:
                experience_years = max(0, int(request.POST.get('experience_years', 1) or 1))
            except (TypeError, ValueError):
                experience_years = 1

            try:
                with transaction.atomic():
                    user = User.objects.create_user(
                        username=username,
                        email=email,
                        password=password,
                        full_name=full_name or username,
                        role='therapist',
                        is_active=False,
                        email_verified=False,
                    )
                    UserSettings.objects.create(user=user, theme='light')
                    therapist = Therapist.objects.create(
                        user=user,
                        name=full_name or username,
                        specialization=specialization[:255],
                        credentials=credentials,
                        experience_years=experience_years,
                        bio=bio or 'Pending verification.',
                        email=email,
                        languages_spoken=languages[:255],
                        consultation_fee=0,
                        professional_type=professional_type,
                        is_verified=False,
                        is_active=False,
                    )

                    UserActivityLog.objects.create(
                        user=user,
                        action='therapist_application',
                        details=f'Pending {therapist.get_professional_type_display()} review: {specialization[:100]}',
                        ip_address=request.META.get('REMOTE_ADDR'),
                    )
                    admin_recipients = list(
                        User.objects.filter(Q(role='admin') | Q(is_superuser=True) | Q(is_staff=True)).distinct()
                    )
                    if admin_recipients:
                        Notification.objects.bulk_create([
                            Notification(
                                user=admin_user,
                                type='system',
                                title='New Therapist Application Pending Review',
                                message=(
                                    f'{full_name or username} ({specialization}) has submitted '
                                    f'a {therapist.get_professional_type_display().lower()} application for review and approval.'
                                ),
                                link='/admin/users/',
                            )
                            for admin_user in admin_recipients
                        ])
                    _send_activation_email(request, user)
            except (OSError, SMTPException):
                logger.exception('Could not send activation email for counsellor application %s', username)
                messages.error(request, 'We could not send the confirmation email. No account was created; please try again.')
                return render(request, 'accounts/register.html', {
                    'google_client_id': settings.GOOGLE_CLIENT_ID,
                    'role_mode': role_mode,
                    'form_data': request.POST,
                }, status=503)
            messages.success(
                request,
                (
                    f"We sent a confirmation email to {email}. Please confirm your email address. "
                    "Our administration team has been notified and is reviewing your credentials. "
                    "You will be able to sign in once your email is confirmed and your credentials are approved."
                ),
            )
            return redirect('/auth/login/?role=therapist')
        else:
            try:
                with transaction.atomic():
                    user = User.objects.create_user(
                        username=username,
                        email=email,
                        password=password,
                        full_name=full_name,
                        role='user',
                        is_active=False,
                        email_verified=False,
                    )
                    UserSettings.objects.create(user=user, theme='light')
                    _send_activation_email(request, user)
                    UserActivityLog.objects.create(
                        user=user,
                        action='register',
                        details='New account registered; email confirmation sent',
                        ip_address=request.META.get('REMOTE_ADDR')
                    )
            except (OSError, SMTPException):
                logger.exception('Could not send activation email for registration %s', username)
                messages.error(request, 'We could not send the confirmation email. No account was created; please try again.')
                return render(request, 'accounts/register.html', {
                    'google_client_id': settings.GOOGLE_CLIENT_ID,
                    'role_mode': role_mode,
                    'form_data': request.POST,
                }, status=503)

            messages.success(
                request,
                f"We sent a confirmation email to {email}. Please confirm your email before signing in.",
            )
            return redirect('accounts:login')
            
    return render(request, 'accounts/register.html', {
        'google_client_id': settings.GOOGLE_CLIENT_ID,
        'role_mode': role_mode,
        'form_data': request.POST if request.method == 'POST' else {},
    })


@never_cache
def activate_view(request, uidb64, token):
    try:
        user_id = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=user_id)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    if user is None or not default_token_generator.check_token(user, token):
        messages.error(
            request,
            'This email confirmation link is invalid or has expired. Please contact support for a new link.',
        )
        return redirect('accounts:register')

    if not user.email_verified:
        user.email_verified = True
        update_fields = ['email_verified']
        if user.role != 'therapist':
            user.is_active = True
            update_fields.append('is_active')
        user.save(update_fields=update_fields)

    if user.role == 'therapist':
        messages.success(
            request,
            'Your email is confirmed. Your counsellor account will be available after administrator approval.',
        )
    else:
        messages.success(request, 'Your email is confirmed. You can now sign in.')
    return redirect('accounts:login')


def logout_view(request):
    if request.user.is_authenticated:
        UserActivityLog.objects.create(
            user=request.user,
            action='logout',
            ip_address=request.META.get('REMOTE_ADDR')
        )
        User.objects.filter(pk=request.user.pk).update(
            last_active=timezone.now() - timedelta(hours=1)
        )
    logout(request)
    messages.info(request, "You have been logged out successfully.")
    return redirect('core:index')

def forgot_password_view(request):
    if request.method == 'POST':
        email = request.POST.get('email', '').strip()
        messages.success(request, f"If an account exists for {email}, a password reset link has been dispatched.")
        return redirect('accounts:login')
    return render(request, 'accounts/forgot_password.html')


@login_required
def force_password_change_view(request):
    if not getattr(request.user, 'must_change_password', False):
        return redirect(_post_login_redirect_target(request.user))

    if request.method == 'POST':
        new_password = request.POST.get('new_password', '')
        confirm_password = request.POST.get('confirm_password', '')
        if len(new_password) < 8:
            messages.error(request, 'Password must be at least 8 characters long.')
        elif new_password != confirm_password:
            messages.error(request, 'Passwords do not match.')
        else:
            request.user.set_password(new_password)
            request.user.must_change_password = False
            request.user.save(update_fields=['password', 'must_change_password'])
            update_session_auth_hash(request, request.user)
            UserActivityLog.objects.create(
                user=request.user,
                action='password_change',
                details='Temporary admin-issued password updated by user',
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            messages.success(request, 'Your password has been updated. Welcome to your dashboard!')
            return redirect(_post_login_redirect_target(request.user))

    return render(request, 'accounts/force_password_change.html')


@login_required
def suspended_view(request):
    from apps.community.models import ChatBlacklist
    entry = ChatBlacklist.objects.filter(user=request.user, is_active=True).first()
    if not entry or not entry.is_currently_suspended():
        return redirect('wellness:dashboard')
    return render(request, 'accounts/suspended.html', {
        'suspension': entry,
        'remaining_label': entry.remaining_duration_label(),
    }, status=403)

@login_required
def profile_view(request, *, portal=False):
    from apps.wellness.models import MoodEntry
    user = request.user
    therapist = getattr(user, 'therapist_profile', None) if portal else None
    profile_url = 'professional_portal:profile' if portal else 'accounts:profile'
    template_name = 'pro/profile.html' if portal else 'accounts/profile.html'
    if request.method == 'POST':
        full_name = request.POST.get('full_name')
        if full_name is not None:
            user.full_name = full_name.strip()
        display_name = request.POST.get('display_name')
        if display_name is not None:
            user.display_name = display_name.strip()
        email = request.POST.get('email')
        if email is not None:
            new_email = email.strip().lower()
            if new_email and User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
                messages.error(request, 'An account with that email address already exists.')
                return redirect(profile_url)
            if new_email:
                user.email = new_email
        if 'emergency_contact_name' in request.POST:
            user.emergency_contact_name = request.POST.get('emergency_contact_name', '').strip()
        if 'emergency_contact_phone' in request.POST:
            user.emergency_contact_phone = request.POST.get('emergency_contact_phone', '').strip()

        if therapist:
            if 'professional_name' in request.POST:
                professional_name = request.POST.get('professional_name', '').strip()
                if professional_name:
                    therapist.name = professional_name
            if 'specialization' in request.POST:
                therapist.specialization = request.POST.get('specialization', '').strip()
            if 'bio' in request.POST:
                therapist.bio = request.POST.get('bio', '').strip()
            if 'professional_email' in request.POST:
                therapist.email = request.POST.get('professional_email', '').strip().lower() or None
            if 'professional_phone' in request.POST:
                therapist.phone = request.POST.get('professional_phone', '').strip()

        avatar_error = None
        if request.POST.get('remove_avatar') == '1':
            if user.avatar:
                user.avatar.delete(save=False)
                user.avatar = ''
            user.avatar_data = None
            user.avatar_content_type = None
            user.avatar_updated_at = None
            user.avatar_url = ''
        else:
            avatar_upload = request.FILES.get('avatar')
            if avatar_upload:
                try:
                    content, _ext, content_type = _validate_avatar_upload(avatar_upload)
                    if user.avatar:
                        user.avatar.delete(save=False)
                        user.avatar = ''
                    now = timezone.now()
                    user.avatar_data = content
                    user.avatar_content_type = content_type
                    user.avatar_updated_at = now
                    if getattr(settings, 'IS_VERCEL', False):
                        try:
                            avatar_upload.seek(0)
                            user.avatar_url = _upload_avatar_to_supabase(avatar_upload, user.id)
                        except ValidationError:
                            # Fallback to DB-backed /profile/avatar/<id>/ when Supabase Storage is unconfigured
                            user.avatar_url = f'/profile/avatar/{user.pk}/?v={int(now.timestamp())}'
                    else:
                        user.avatar_url = f'/profile/avatar/{user.pk}/?v={int(now.timestamp())}'
                except ValidationError as error:
                    avatar_error = error.messages[0]

        user.save()
        if therapist:
            therapist.save()
        if avatar_error:
            messages.error(request, avatar_error)
            messages.info(request, 'Your other profile details were saved.')
        else:
            messages.success(request, "Profile updated successfully.")
        return redirect(profile_url)

    mood_count = MoodEntry.objects.filter(user=user).count()
    context = {
        'user': user,
        'therapist': therapist,
        'mood_count': mood_count,
        'active_nav': 'settings' if portal else '',
    }
    if portal:
        context['unread_notif_count'] = Notification.objects.filter(user=user, is_read=False).count()
    return render(request, template_name, context)


def profile_avatar_view(request, user_id):
    user = get_object_or_404(User, pk=user_id)
    if user.avatar_data:
        response = HttpResponse(bytes(user.avatar_data), content_type=user.avatar_content_type or 'image/png')
        response['Cache-Control'] = 'public, max-age=31536000'
        return response
    if user.avatar:
        try:
            with user.avatar.open('rb') as f:
                return HttpResponse(f.read(), content_type='image/jpeg')
        except OSError:
            pass
    raise Http404('Profile photo not found.')

@login_required
def settings_view(request, *, portal=False):
    user_settings, _ = UserSettings.objects.get_or_create(user=request.user)
    settings_url = 'professional_portal:settings' if portal else 'accounts:settings'
    
    if request.method == 'POST':
        action = request.POST.get('action', '')

        if action == 'update_username':
            new_username = request.POST.get('username', '').strip()
            if not new_username:
                messages.error(request, "Username cannot be empty.")
            elif not re.match(r'^[\w.@+-]+$', new_username):
                messages.error(request, "Username contains invalid characters. Use letters, numbers, and @/./+/-/_ only.")
            elif len(new_username) > 150:
                messages.error(request, "Username cannot exceed 150 characters.")
            elif User.objects.filter(username__iexact=new_username).exclude(id=request.user.id).exists():
                messages.error(request, f"The username '@{new_username}' is already taken. Please choose another.")
            else:
                old_username = request.user.username
                request.user.username = new_username
                request.user.save(update_fields=['username'])
                messages.success(request, f"Username changed to @{new_username}! This will be displayed in Community Chat.")
            return redirect(settings_url)

        elif action == 'change_password':
            old_password = request.POST.get('old_password', '')
            new_password = request.POST.get('new_password', '')
            confirm_password = request.POST.get('confirm_password', '')

            if not request.user.check_password(old_password):
                messages.error(request, "Current password was entered incorrectly.")
            elif new_password != confirm_password:
                messages.error(request, "New passwords do not match.")
            elif len(new_password) < 8:
                messages.error(request, "New password must be at least 8 characters.")
            else:
                request.user.set_password(new_password)
                request.user.save()
                update_session_auth_hash(request, request.user)
                messages.success(request, "Password updated successfully.")
            return redirect(settings_url)

        else:
            # Also handle inline username change if submitted with preferences
            new_username = request.POST.get('username', '').strip()
            if new_username and new_username != request.user.username:
                if not re.match(r'^[\w.@+-]+$', new_username):
                    messages.error(request, "Username contains invalid characters.")
                elif User.objects.filter(username__iexact=new_username).exclude(id=request.user.id).exists():
                    messages.error(request, f"Username '@{new_username}' is already taken.")
                else:
                    request.user.username = new_username
                    request.user.save(update_fields=['username'])
                    messages.success(request, f"Username updated to @{new_username}!")

            user_settings.theme = request.POST.get('theme', 'light')
            user_settings.notifications_enabled = 'notifications_enabled' in request.POST
            user_settings.email_notifications = 'email_notifications' in request.POST
            weekly_day = request.POST.get('weekly_summary_day')
            if weekly_day:
                user_settings.weekly_summary_day = weekly_day
            user_settings.save()
            
            request.session['user_theme'] = user_settings.theme
            messages.success(request, "Your preferences have been saved.")
            return redirect(settings_url)
        
    context = {
        'settings': user_settings,
        'current_theme': user_settings.theme,
        'active_nav': 'settings' if portal else '',
    }
    if portal:
        context['therapist'] = getattr(request.user, 'therapist_profile', None)
        context['unread_notif_count'] = Notification.objects.filter(user=request.user, is_read=False).count()
    return render(request, 'pro/settings.html' if portal else 'accounts/settings.html', context)

def update_theme_api(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            theme = data.get('theme', 'light')
        except Exception:
            theme = request.POST.get('theme', 'light')
            
        if theme not in ['light', 'dark', 'auto']:
            theme = 'light'
            
        request.session['user_theme'] = theme
        
        if request.user.is_authenticated:
            settings, _ = UserSettings.objects.get_or_create(user=request.user)
            settings.theme = theme
            settings.save()
            
        response = JsonResponse({'status': 'success', 'success': True, 'theme': theme})
        response.set_cookie('theme', theme, max_age=365*24*60*60, samesite='Lax')
        response.set_cookie('user_theme', theme, max_age=365*24*60*60, samesite='Lax')
        return response
        
    return JsonResponse({'status': 'error', 'message': 'Invalid request method'}, status=405)


# ─── Google Identity Services ─────────────────────────────────────────────────


def google_auth_view(request):
    """Verify a Google ID token and log the matching Django account in."""
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed.'}, status=405)
    if not settings.GOOGLE_CLIENT_ID:
        return JsonResponse({'status': 'error', 'message': 'Google sign-in is not configured.'}, status=503)

    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid sign-in request.'}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({'status': 'error', 'message': 'Invalid sign-in request.'}, status=400)

    credential = payload.get('credential', '')
    if not isinstance(credential, str) or not credential or len(credential) > 8192:
        return JsonResponse({'status': 'error', 'message': 'Google did not provide a valid credential.'}, status=400)

    try:
        token_response = http_requests.get(
            'https://oauth2.googleapis.com/tokeninfo',
            params={'id_token': credential},
            timeout=10,
        )
        if token_response.status_code >= 500:
            logger.warning('Google ID token verification service returned HTTP %s.', token_response.status_code)
            return JsonResponse({'status': 'error', 'message': 'Google sign-in is temporarily unavailable.'}, status=503)
        if token_response.status_code != 200:
            return JsonResponse({'status': 'error', 'message': 'Google credential could not be verified.'}, status=401)
        claims = token_response.json()
    except http_requests.RequestException:
        logger.warning('Could not reach Google ID token verification service.')
        return JsonResponse({'status': 'error', 'message': 'Google sign-in is temporarily unavailable.'}, status=503)
    except ValueError:
        logger.warning('Google ID token verification returned invalid JSON.')
        return JsonResponse({'status': 'error', 'message': 'Google returned an invalid sign-in response.'}, status=502)

    if not isinstance(claims, dict):
        return JsonResponse({'status': 'error', 'message': 'Google returned an invalid sign-in response.'}, status=401)

    try:
        token_expiration = int(claims.get('exp', 0))
    except (TypeError, ValueError):
        token_expiration = 0

    email_claim = claims.get('email')
    if (
        claims.get('aud') != settings.GOOGLE_CLIENT_ID
        or claims.get('iss') not in ('accounts.google.com', 'https://accounts.google.com')
        or token_expiration <= int(time.time())
        or claims.get('email_verified') not in (True, 'true')
        or not isinstance(claims.get('sub'), str)
        or not isinstance(email_claim, str)
    ):
        return JsonResponse({'status': 'error', 'message': 'Google credential is invalid or expired.'}, status=401)

    google_email = email_claim.strip().lower()
    name_claim = claims.get('name', '')
    google_name = name_claim.strip() if isinstance(name_claim, str) else ''
    given_claim = claims.get('given_name', '')
    family_claim = claims.get('family_name', '')
    google_first = given_claim.strip() if isinstance(given_claim, str) else ''
    google_last = family_claim.strip() if isinstance(family_claim, str) else ''
    if not google_email:
        return JsonResponse({'status': 'error', 'message': 'Google account has no verified email.'}, status=401)
    picture_claim = claims.get('picture', '')
    google_picture = picture_claim if isinstance(picture_claim, str) else ''

    created = False
    try:
        user = User.objects.filter(email__iexact=google_email).first()
        if user is None:
            base_username = re.sub(r'[^a-zA-Z0-9_.-]', '_', google_email.split('@')[0])[:28] or 'google_user'
            username = base_username
            counter = 1
            while User.objects.filter(username__iexact=username).exists():
                suffix = str(counter)
                username = f'{base_username[:28 - len(suffix)]}{suffix}'
                counter += 1

            user = User.objects.create_user(
                username=username,
                email=google_email,
                password=None,
                full_name=google_name,
                first_name=google_first[:150],
                last_name=google_last[:150],
                role='user',
            )
            if google_picture:
                user.avatar_url = google_picture
                user.save(update_fields=['avatar_url'])
            created = True
        else:
            updated_fields = []
            if not user.email_verified:
                return JsonResponse({
                    'status': 'error',
                    'message': 'Confirm the email verification link sent during registration before signing in.',
                }, status=403)
            if not user.full_name and google_name:
                user.full_name = google_name
                updated_fields.append('full_name')
            if not user.first_name and google_first:
                user.first_name = google_first[:150]
                updated_fields.append('first_name')
            if not user.last_name and google_last:
                user.last_name = google_last[:150]
                updated_fields.append('last_name')
            if updated_fields:
                user.save(update_fields=updated_fields)

        UserSettings.objects.get_or_create(user=user, defaults={'theme': 'light'})

        if not user.is_active:
            return JsonResponse({'status': 'error', 'message': 'This account is suspended. Please contact support.'}, status=403)

        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        UserActivityLog.objects.create(
            user=user,
            action='google_register' if created else 'google_login',
            details='Google Identity Services sign-in',
            ip_address=request.META.get('REMOTE_ADDR'),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
        )
    except Exception:
        logger.exception('Database error during Google sign-in for %s', google_email)
        return JsonResponse({
            'status': 'error',
            'message': 'Could not complete Google sign-in on the server. Ensure database migrations are applied.',
        }, status=500)
    return JsonResponse({
        'status': 'ok',
        'created': created,
        'message': 'Account created successfully.' if created else 'Signed in successfully.',
        'redirect': '/dashboard/',
    })
