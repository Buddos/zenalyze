from decimal import Decimal, InvalidOperation
import json

from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Sum
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.models import UserActivityLog
from apps.notifications.models import Notification

from .models import (
    Therapist,
    TherapistConversation,
    TherapistMessage,
    TherapyPaymentTransaction,
    TherapyRoomSignal,
    TherapySession,
    WalletTransaction,
)
from .messaging import (
    MESSAGE_MAX_LENGTH,
    MessageRateLimitExceeded,
    consume_message_rate_limit,
    create_conversation_message,
    mark_messages_read,
    serialize_messages,
)
from .payments import (
    create_booking_with_payment,
    get_or_create_therapist_wallet,
    normalize_kenyan_phone,
    process_gateway_callback,
    release_session_funds,
    request_therapist_payout,
)


@login_required
def therapists_view(request):
    therapists = list(
        Therapist.objects.filter(
            is_verified=True,
            user__isnull=False,
            user__is_active=True,
            user__role='therapist',
        )
        .select_related('user')
        .order_by('-is_featured', 'display_order', 'name')
    )
    for therapist in therapists:
        image = therapist.profile_image.strip()
        therapist.directory_profile_image = (
            image
            if not image.startswith('//') and (image.startswith('/') or image.startswith('https://'))
            else ''
        )
    session_candidates = (
        TherapySession.objects.filter(user=request.user)
        .filter(status__in=('pending', 'scheduled', 'confirmed', 'in_progress', 'rescheduled'))
        .select_related('therapist', 'payment_transaction')
        .order_by('-session_date', '-created_at')
    )
    now = timezone.now()
    user_sessions = [
        session for session in session_candidates
        if session.room_access_state(now) != 'ended'
    ]

    return render(request, 'therapists/therapists.html', {
        'active_nav': 'therapists',
        'therapists': therapists,
        'user_sessions': user_sessions,
        'message_counsellor_id': request.GET.get('message_counsellor', ''),
    })


@require_http_methods(['GET', 'POST'])
def client_conversation_api(request, therapist_id):
    if not request.user.is_authenticated:
        return JsonResponse(
            {'error': 'Your sign-in session has expired. Please sign in again.'},
            status=401,
        )
    if request.user.role != 'user':
        return JsonResponse(
            {'error': 'Only client accounts can start counsellor enquiries.'},
            status=403,
        )
    therapist = Therapist.objects.select_related('user').filter(
        id=therapist_id,
        is_verified=True,
        user__is_active=True,
        user__role='therapist',
    ).first()
    if therapist is None:
        return JsonResponse({'error': 'This counsellor is not available.'}, status=404)
    conversation = TherapistConversation.objects.filter(
        client=request.user,
        therapist=therapist,
    ).first()

    if request.method == 'GET':
        message_rows = []
        if conversation:
            mark_messages_read(conversation, request.user)
            message_rows = serialize_messages(conversation, request.user)
            notification_link = (
                f"{reverse('therapists:therapists')}?message_counsellor={therapist.id}"
            )
            Notification.objects.filter(
                user=request.user,
                type='message',
                link=notification_link,
                is_read=False,
            ).update(is_read=True, read_at=timezone.now())
            cache.delete(f'ctx_notifs_{request.user.id}')
        profile_image = therapist.profile_image.strip()
        if profile_image.startswith('//') or not (
            profile_image.startswith('/') or profile_image.startswith('https://')
        ):
            profile_image = ''
        return JsonResponse({
            'conversation_id': conversation.id if conversation else None,
            'client_id': request.user.id,
            'counsellor': {
                'id': therapist.id,
                'name': therapist.name,
                'verified': therapist.is_verified,
                'specialisation': therapist.specialization or 'General counselling',
                'experience_years': therapist.experience_years,
                'languages': therapist.languages_spoken,
                'available': therapist.is_active,
                'profile_image': profile_image,
            },
            'messages': message_rows,
        })

    body = request.POST.get('message', '').strip()
    if not body:
        return JsonResponse({'error': 'Write a message before sending.'}, status=400)
    if len(body) > MESSAGE_MAX_LENGTH:
        return JsonResponse({
            'error': f'Messages must be {MESSAGE_MAX_LENGTH} characters or fewer.'
        }, status=400)
    if consume_message_rate_limit(request.user.id):
        return JsonResponse({'error': 'You are sending messages too quickly. Please wait a moment.'}, status=429)

    with transaction.atomic():
        conversation, _ = TherapistConversation.objects.get_or_create(
            client=request.user,
            therapist=therapist,
        )
        try:
            message = create_conversation_message(conversation, request.user, body)
        except MessageRateLimitExceeded:
            return JsonResponse({'error': 'You have reached the conversation message limit. Please wait a minute.'}, status=429)
    return JsonResponse({
        'conversation_id': conversation.id,
        'message': serialize_messages(conversation, request.user, limit=1)[0],
        'status': 'sent',
    })


@login_required
def my_appointments_view(request):
    sessions = (
        TherapySession.objects.filter(user=request.user)
        .select_related('therapist', 'payment_transaction')
        .order_by('-session_date', '-session_time', '-created_at')
    )
    for session in sessions:
        session.room_state = session.room_access_state()
        session.has_room_link = (
            session.room_link_available and session.room_state != 'ended'
        )
        session.can_join_room = session.has_room_link and session.room_state == 'live'
    return render(request, 'therapists/my_appointments.html', {
        'active_nav': 'my_appointments',
        'sessions': sessions,
    })


@login_required
@require_POST
def book_session_view(request):
    therapist_id = request.POST.get('therapist_id')
    therapist = get_object_or_404(
        Therapist,
        id=therapist_id,
        is_active=True,
        is_verified=True,
        user__is_active=True,
        user__role='therapist',
    )
    session_date = request.POST.get('session_date', '').strip()
    session_time = request.POST.get('session_time', '').strip() or None
    notes = request.POST.get('notes', '').strip()
    provider = request.POST.get('payment_provider', 'payhero').strip()
    if provider not in ('payhero', 'daraja', 'instant_checkout'):
        provider = 'payhero'
    phone_number = request.POST.get('payment_phone', '').strip()

    if not session_date:
        messages.error(request, 'Please select a preferred session date.')
        return redirect('therapists:therapists')

    if therapist.is_paid_professional and provider in ('payhero', 'daraja'):
        if not normalize_kenyan_phone(phone_number):
            messages.error(request, 'Enter a valid Kenyan M-Pesa number (e.g. 0712345678 or 254712345678) to complete booking payment.')
            return redirect('therapists:therapists')

    session, payment_tx = create_booking_with_payment(
        user=request.user,
        therapist=therapist,
        session_date=session_date,
        session_time=session_time,
        notes=notes,
        provider=provider,
        phone_number=phone_number,
        auto_confirm=True,
    )

    if session.gross_amount > Decimal('0.00'):
        messages.success(
            request,
            (
                f'Booking confirmed with {therapist.name} for {session_date}! '
                f'Paid KES {session.gross_amount:,.2f} (KES {session.therapist_net_amount:,.2f} credited to '
                f"{therapist.name}'s escrow wallet, KES {session.platform_fee_amount:,.2f} Zenalyze platform fee). "
                f'Ref: {payment_tx.external_reference}.'
            ),
        )
    else:
        messages.success(request, f'Session booked with {therapist.name} for {session_date}. Therapist has been notified.')

    return redirect('therapists:therapists')


def _resolve_therapist_for_wallet(request):
    if hasattr(request.user, 'therapist_profile'):
        return request.user.therapist_profile
    return None


@login_required
def therapist_wallet_view(request):
    therapist = _resolve_therapist_for_wallet(request)
    if not therapist or not (therapist.is_verified and therapist.is_active):
        return HttpResponseForbidden('Verified therapist account required to view therapist wallet.')

    wallet = get_or_create_therapist_wallet(therapist)
    sessions = (
        TherapySession.objects.filter(therapist=therapist)
        .select_related('user', 'payment_transaction')
        .order_by('-session_date', '-created_at')[:30]
    )
    ledger = WalletTransaction.objects.filter(wallet=wallet)[:30]

    return render(request, 'therapists/wallet.html', {
        'active_nav': 'therapists',
        'therapist': therapist,
        'wallet': wallet,
        'sessions': sessions,
        'ledger': ledger,
        'all_therapists': [],
        'is_admin': False,
        'platform_totals': {},
    })


@login_required
@require_POST
def complete_session_view(request, session_id):
    session = get_object_or_404(TherapySession.objects.select_related('therapist'), id=session_id)
    is_owner_therapist = session.therapist.user_id == request.user.id
    if not (is_owner_therapist or getattr(request.user, 'is_admin_user', False)):
        return HttpResponseForbidden('Only the assigned therapist or an admin can complete this session.')

    released = release_session_funds(session)
    if released:
        messages.success(
            request,
            f'Session #{session.id} marked completed. KES {session.therapist_net_amount:,.2f} released to available wallet balance.',
        )
    else:
        messages.info(request, f'Session #{session.id} funds were already released.')

    if request.POST.get('next') == 'portal':
        return redirect('/pro/appointments/')
    redirect_url = '/pro/appointments/'
    if getattr(request.user, 'is_admin_user', False):
        redirect_url = f'/therapy/wallet/?therapist_id={session.therapist_id}'
    return redirect(redirect_url)


@login_required
@require_POST
def request_payout_view(request):
    therapist = _resolve_therapist_for_wallet(request)
    if (
        not therapist
        or not therapist.is_verified
        or not therapist.is_active
        or not therapist.is_paid_professional
    ):
        return HttpResponseForbidden('Verified, active paid professional account required.')

    wallet = get_or_create_therapist_wallet(therapist)
    try:
        amount = Decimal((request.POST.get('amount') or '0').strip())
    except (InvalidOperation, ValueError):
        messages.error(request, 'Enter a valid payout amount.')
        if request.POST.get('next') == 'portal_earnings':
            return redirect('/pro/earnings/')
        return redirect(f'/therapy/wallet/?therapist_id={therapist.id}')

    payout_phone = (request.POST.get('payout_phone') or '').strip()
    try:
        request_therapist_payout(wallet, amount, payout_phone)
        messages.success(
            request,
            f'Payout of KES {amount:,.2f} queued for M-Pesa disbursement to {wallet.payout_phone or payout_phone}.',
        )
    except ValueError as exc:
        messages.error(request, str(exc))

    if request.POST.get('next') == 'portal_earnings':
        return redirect('/pro/earnings/')
    if request.POST.get('next') == 'portal':
        return redirect('/pro/appointments/')
    if getattr(request.user, 'is_admin_user', False):
        return redirect(f'/therapy/wallet/?therapist_id={therapist.id}')
    return redirect('/pro/appointments/')


@csrf_exempt
@require_POST
def payment_webhook_view(request, provider):
    """Callback endpoint ready for PayHero and Safaricom Daraja STK Push webhooks."""
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON payload'}, status=400)

    tx, settled = process_gateway_callback(provider, payload)
    if not tx:
        return JsonResponse({'status': 'ignored', 'reason': 'Transaction reference not found'}, status=404)

    return JsonResponse({
        'status': 'ok',
        'provider': provider,
        'reference': tx.external_reference,
        'payment_status': tx.status,
        'settled_to_wallet': settled,
    })


def therapist_register_view(request):
    if request.user.is_authenticated and (
        hasattr(request.user, 'therapist_profile') and request.user.therapist_profile.is_verified
    ):
        return redirect('/pro/')
    return redirect('/auth/register/?role=therapist')


def therapist_login_view(request):
    if request.user.is_authenticated and (
        hasattr(request.user, 'therapist_profile') and request.user.therapist_profile.is_verified
    ):
        return redirect('/pro/')
    return redirect('/auth/login/?role=therapist')


@login_required
def therapist_portal_dashboard_view(request):
    if getattr(request.user, 'must_change_password', False):
        return redirect('accounts:force_password_change')

    therapist = getattr(request.user, 'therapist_profile', None)
    if not therapist:
        return HttpResponseForbidden('Therapist account required to access the Therapist Portal.')
    if not (therapist.is_verified and therapist.is_active):
        messages.warning(request, 'Your therapist profile is pending admin verification and certification approval.')
        return redirect('wellness:dashboard')

    wallet = get_or_create_therapist_wallet(therapist) if therapist else None
    bookings = (
        TherapySession.objects.filter(therapist=therapist)
        .select_related('user', 'payment_transaction')
        .order_by('-session_date', '-created_at')
        if therapist else []
    )
    upcoming_count = sum(1 for b in bookings if b.status in ('pending', 'confirmed'))
    completed_count = sum(1 for b in bookings if b.status == 'completed')
    therapist_notifications = Notification.objects.filter(user=request.user).order_by('-created_at')[:12]
    unread_notif_count = Notification.objects.filter(user=request.user, is_read=False).count()
    ledger = WalletTransaction.objects.filter(wallet=wallet)[:20] if wallet else []

    return render(request, 'therapists/portal_dashboard.html', {
        'active_nav': 'therapist_portal',
        'therapist': therapist,
        'wallet': wallet,
        'bookings': bookings,
        'upcoming_count': upcoming_count,
        'completed_count': completed_count,
        'therapist_notifications': therapist_notifications,
        'unread_notif_count': unread_notif_count,
        'ledger': ledger,
        'is_admin': False,
        'all_therapists': [],
    })


@login_required
@require_POST
def therapist_profile_update_view(request):
    therapist = getattr(request.user, 'therapist_profile', None)
    if not therapist:
        return HttpResponseForbidden('Therapist account required.')

    specialization = request.POST.get('specialization', '').strip()
    languages = request.POST.get('languages', '').strip()
    bio = request.POST.get('bio', '').strip()
    payout_phone = request.POST.get('payout_phone', '').strip()
    is_active = 'is_available' in request.POST

    if specialization:
        therapist.specialization = specialization[:150]
    if languages:
        therapist.languages_spoken = languages[:255]
    if bio:
        therapist.bio = bio
    therapist.is_active = is_active

    if therapist.is_paid_professional:
        try:
            fee = Decimal((request.POST.get('consultation_fee') or str(therapist.consultation_fee)).strip())
            if fee > Decimal('0.00'):
                therapist.consultation_fee = fee
        except (InvalidOperation, ValueError):
            pass

    therapist.save()
    if payout_phone and therapist.is_paid_professional:
        wallet = get_or_create_therapist_wallet(therapist)
        wallet.payout_phone = normalize_kenyan_phone(payout_phone) or payout_phone[:30]
        wallet.save(update_fields=['payout_phone'])

    messages.success(request, 'Therapist profile & fee settings updated.')
    return redirect('/pro/')


def _is_room_participant(user, session):
    return user.is_authenticated and (
        session.user_id == user.id or (session.therapist.user_id and session.therapist.user_id == user.id)
    )


@login_required
def therapy_room_view(request, room_code):
    session = get_object_or_404(
        TherapySession.objects.select_related('user', 'therapist', 'therapist__user'),
        room_code=room_code,
    )
    if not _is_room_participant(request.user, session):
        return HttpResponseForbidden('Only the booked client and assigned therapist can enter this therapy room.')

    now = timezone.now()
    room_state = session.room_access_state(now=now)
    seconds_until_start = max(0, int((session.scheduled_start_dt - now).total_seconds()))
    seconds_remaining = max(0, int((session.scheduled_end_dt - now).total_seconds()))
    is_therapist = bool(session.therapist.user_id and session.therapist.user_id == request.user.id)
    peer_name = session.user.display_title if is_therapist else session.therapist.name
    dashboard_url = (
        reverse('professional_portal:overview')
        if is_therapist
        else reverse('wellness:dashboard')
    )

    return render(request, 'therapists/therapy_room.html', {
        'session': session,
        'room_state': room_state,
        'seconds_until_start': seconds_until_start,
        'seconds_remaining': seconds_remaining,
        'is_therapist': is_therapist,
        'dashboard_url': dashboard_url,
        'peer_name': peer_name,
        'my_name': request.user.display_title,
    })


@login_required
def therapy_room_signal_api(request, room_code):
    session = get_object_or_404(
        TherapySession.objects.select_related('user', 'therapist'),
        room_code=room_code,
    )
    if not _is_room_participant(request.user, session):
        return JsonResponse({'status': 'forbidden'}, status=403)

    now = timezone.now()
    room_state = session.room_access_state(now=now)

    if request.method == 'POST':
        try:
            body = json.loads(request.body.decode('utf-8') or '{}')
        except (UnicodeDecodeError, json.JSONDecodeError):
            body = {}
        signal_type = (body.get('signal_type') or '').strip()[:20]
        payload = body.get('payload', {})
        if not isinstance(payload, str):
            payload = json.dumps(payload)

        if signal_type == 'end':
            session.room_ended_at = now
            session.save(update_fields=['room_ended_at'])
            TherapyRoomSignal.objects.create(
                session=session,
                sender=request.user,
                signal_type='end',
                payload=json.dumps({'ended_by': request.user.display_title}),
            )
            return JsonResponse({'status': 'ok', 'room_state': 'ended'})

        if room_state != 'live':
            return JsonResponse({'status': 'closed', 'room_state': room_state}, status=403)

        if signal_type not in ('offer', 'answer', 'ice', 'media_state', 'chat', 'presence'):
            return JsonResponse({'status': 'invalid_signal'}, status=400)

        sig = TherapyRoomSignal.objects.create(
            session=session,
            sender=request.user,
            signal_type=signal_type,
            payload=payload[:16000],
        )
        return JsonResponse({'status': 'ok', 'id': sig.id})

    since_id = 0
    try:
        since_id = int(request.GET.get('since_id', 0) or 0)
    except (TypeError, ValueError):
        since_id = 0

    signals = [
        {
            'id': s.id,
            'sender_id': s.sender_id,
            'sender_name': s.sender.display_title,
            'is_self': s.sender_id == request.user.id,
            'signal_type': s.signal_type,
            'payload': s.payload,
        }
        for s in TherapyRoomSignal.objects.filter(session=session, id__gt=since_id).select_related('sender')[:80]
    ]
    seconds_remaining = max(0, int((session.scheduled_end_dt - now).total_seconds()))
    return JsonResponse({
        'status': 'ok',
        'room_state': room_state,
        'seconds_remaining': seconds_remaining,
        'signals': signals,
    })
