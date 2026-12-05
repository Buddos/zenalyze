from decimal import Decimal, InvalidOperation
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import (
    Therapist,
    TherapyPaymentTransaction,
    TherapyResource,
    TherapySession,
    WalletTransaction,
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
    therapists = list(Therapist.objects.filter(is_active=True).order_by('-is_featured', 'display_order', 'name'))
    user_sessions = (
        TherapySession.objects.filter(user=request.user)
        .select_related('therapist', 'payment_transaction')
        .order_by('-session_date', '-created_at')
    )
    resources = TherapyResource.objects.filter(is_active=True)[:6]
    has_therapist_wallet = hasattr(request.user, 'therapist_profile') or getattr(request.user, 'is_admin_user', False)

    return render(request, 'therapists/therapists.html', {
        'active_nav': 'therapists',
        'therapists': therapists,
        'user_sessions': user_sessions,
        'resources': resources,
        'has_therapist_wallet': has_therapist_wallet,
    })


@login_required
@require_POST
def book_session_view(request):
    therapist_id = request.POST.get('therapist_id')
    therapist = get_object_or_404(Therapist, id=therapist_id, is_active=True)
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

    if therapist.consultation_fee > Decimal('0.00') and provider in ('payhero', 'daraja'):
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
    if getattr(request.user, 'is_admin_user', False):
        tid = request.GET.get('therapist_id') or request.POST.get('therapist_id')
        if tid:
            return get_object_or_404(Therapist, id=tid)
        return Therapist.objects.filter(is_active=True).first()
    return None


@login_required
def therapist_wallet_view(request):
    therapist = _resolve_therapist_for_wallet(request)
    is_admin = getattr(request.user, 'is_admin_user', False)
    if not therapist and not is_admin:
        return HttpResponseForbidden('Therapist or admin access required to view therapist wallets.')

    all_therapists = Therapist.objects.filter(is_active=True).order_by('name') if is_admin else []
    wallet = get_or_create_therapist_wallet(therapist) if therapist else None
    sessions = (
        TherapySession.objects.filter(therapist=therapist)
        .select_related('user', 'payment_transaction')
        .order_by('-session_date', '-created_at')[:30]
        if therapist else []
    )
    ledger = WalletTransaction.objects.filter(wallet=wallet)[:30] if wallet else []
    platform_totals = TherapyPaymentTransaction.objects.filter(status='completed').aggregate(
        gross_total=Sum('gross_amount'),
        platform_fee_total=Sum('platform_fee_amount'),
        therapist_net_total=Sum('therapist_net_amount'),
    )

    return render(request, 'therapists/wallet.html', {
        'active_nav': 'therapists',
        'therapist': therapist,
        'wallet': wallet,
        'sessions': sessions,
        'ledger': ledger,
        'all_therapists': all_therapists,
        'is_admin': is_admin,
        'platform_totals': platform_totals,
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

    redirect_url = '/therapy/wallet/'
    if getattr(request.user, 'is_admin_user', False):
        redirect_url = f'/therapy/wallet/?therapist_id={session.therapist_id}'
    return redirect(redirect_url)


@login_required
@require_POST
def request_payout_view(request):
    therapist = _resolve_therapist_for_wallet(request)
    if not therapist:
        return HttpResponseForbidden('Therapist or admin access required.')

    wallet = get_or_create_therapist_wallet(therapist)
    try:
        amount = Decimal((request.POST.get('amount') or '0').strip())
    except (InvalidOperation, ValueError):
        messages.error(request, 'Enter a valid payout amount.')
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

    if getattr(request.user, 'is_admin_user', False):
        return redirect(f'/therapy/wallet/?therapist_id={therapist.id}')
    return redirect('therapists:wallet')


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
