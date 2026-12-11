from decimal import Decimal
import re
import uuid

from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import F
from django.urls import reverse
from django.utils import timezone

from apps.notifications.models import Notification
from .models import (
    TherapistWallet,
    TherapyPaymentTransaction,
    TherapySession,
    WalletTransaction,
)


def normalize_kenyan_phone(raw_phone):
    """Normalize Kenyan phone numbers (07..., 01..., +254...) to 254XXXXXXXXX."""
    digits = re.sub(r'\D', '', raw_phone or '')
    if digits.startswith('0') and len(digits) == 10 and digits[1] in ('1', '7'):
        return '254' + digits[1:]
    if digits.startswith('254') and len(digits) == 12:
        return digits
    if len(digits) == 9 and digits[0] in ('1', '7'):
        return '254' + digits
    return ''


def get_or_create_therapist_wallet(therapist):
    wallet, _ = TherapistWallet.objects.get_or_create(
        therapist=therapist,
        defaults={
            'currency': 'KES',
            'payout_phone': normalize_kenyan_phone(therapist.phone or therapist.whatsapp),
        },
    )
    return wallet


def notify_therapist_and_client(session):
    """Notify both therapist and client when a booking is scheduled."""
    therapist = session.therapist
    client_name = session.user.display_title or session.user.username
    date_str = session.session_date.strftime('%b %d, %Y')
    time_str = session.session_time.strftime('%I:%M %p') if session.session_time else 'Flexible time'
    is_paid = session.gross_amount > Decimal('0.00')

    client_room_link = (
        reverse('professional_portal:client_session_room', args=[session.room_code])
        if session.room_code
        else '/therapy/'
    )
    counselor_room_link = (
        reverse('professional_portal:counselor_session_room', args=[session.room_code])
        if session.room_code
        else '/therapy/'
    )
    if therapist.user_id:
        Notification.objects.create(
            user=therapist.user,
            type='wellness',
            title=f'New {"Paid " if is_paid else ""}Booking: {client_name}',
            message=(
                f'{client_name} booked a {session.duration_minutes}-min session on {date_str} at {time_str}. '
                + (
                    f'KES {session.therapist_net_amount:,.2f} has been credited to your escrow wallet. '
                    if is_paid else 'No payment is required for this appointment. '
                )
                + f'Therapy Room: {counselor_room_link}'
            ),
            link=counselor_room_link,
            icon='calendar-check',
            priority='high',
        )
        cache.delete(f'ctx_notifs_{therapist.user_id}')

    if therapist.email:
        send_mail(
            subject=f'Zenalyze Booking Scheduled: {client_name} ({date_str})',
            message=(
                f'Hello {therapist.name},\n\n'
                f'A new therapy session has been booked on Zenalyze:\n'
                f'- Client: {client_name}\n'
                f'- Date: {date_str}\n'
                f'- Time: {time_str}\n'
                f'- Therapy Room: {counselor_room_link}\n'
                + (
                    f'- Gross Fee Paid: KES {session.gross_amount:,.2f}\n'
                    f'- Zenalyze Platform Fee ({therapist.platform_fee_rate}%): KES {session.platform_fee_amount:,.2f}\n'
                    f'- Your Wallet Credit (Escrow): KES {session.therapist_net_amount:,.2f}\n\n'
                    f'Once you complete the session, mark it completed in your Therapist Wallet to release funds '
                    f'to your available balance.\n'
                    if is_paid else '- No payment is required for this appointment.\n'
                )
            ),
            from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@zenalyze.app'),
            recipient_list=[therapist.email],
            fail_silently=True,
        )

    Notification.objects.create(
        user=session.user,
        type='wellness',
        title=f'Session Confirmed with {therapist.name}',
        message=(
            f'Your {session.duration_minutes}-min session on {date_str} ({time_str}) is confirmed. '
            f'Your temporary Therapy Room ({client_room_link}) unlocks at the scheduled session time.'
        ),
        link=client_room_link,
        icon='check-circle',
        priority='high',
    )
    cache.delete(f'ctx_notifs_{session.user_id}')

    session.therapist_notified_at = timezone.now()
    session.save(update_fields=['therapist_notified_at'])


@transaction.atomic
def settle_booking_payment(payment_tx, external_reference='', mpesa_receipt='', payload=None):
    """Atomically mark a payment completed, credit therapist escrow wallet, and notify therapist."""
    locked_tx = TherapyPaymentTransaction.objects.select_for_update().select_related(
        'session', 'therapist', 'user'
    ).get(pk=payment_tx.pk)

    if locked_tx.status == 'completed':
        return locked_tx, False

    now = timezone.now()
    locked_tx.status = 'completed'
    locked_tx.paid_at = now
    if external_reference:
        locked_tx.external_reference = external_reference
    if mpesa_receipt:
        locked_tx.mpesa_receipt = mpesa_receipt
    if payload is not None:
        locked_tx.callback_payload = payload
    locked_tx.save()

    session = locked_tx.session
    session.payment_status = 'paid'
    session.status = 'scheduled'
    session.save(update_fields=['payment_status', 'status'])

    wallet = get_or_create_therapist_wallet(locked_tx.therapist)
    TherapistWallet.objects.filter(pk=wallet.pk).update(
        pending_balance=F('pending_balance') + locked_tx.therapist_net_amount,
    )
    wallet.refresh_from_db()

    WalletTransaction.objects.create(
        wallet=wallet,
        session=session,
        tx_type='escrow_credit',
        gross_amount=locked_tx.gross_amount,
        platform_fee_amount=locked_tx.platform_fee_amount,
        net_amount=locked_tx.therapist_net_amount,
        description=(
            f'Escrow credit for session #{session.id} with {locked_tx.user.username} '
            f'(Zenalyze fee: KES {locked_tx.platform_fee_amount:,.2f})'
        ),
    )

    notify_therapist_and_client(session)
    return locked_tx, True


@transaction.atomic
def create_booking_with_payment(
    *,
    user,
    therapist,
    session_date,
    session_time=None,
    notes='',
    provider='payhero',
    phone_number='',
    auto_confirm=True,
):
    """Create a TherapySession + TherapyPaymentTransaction and optionally settle into escrow immediately."""
    gross, platform_fee, therapist_net = therapist.calculate_fee_split()
    normalized_phone = normalize_kenyan_phone(phone_number)
    reference = f'ZEN-{uuid.uuid4().hex[:10].upper()}'

    session = TherapySession.objects.create(
        user=user,
        therapist=therapist,
        session_date=session_date,
        session_time=session_time,
        notes=notes,
        status='scheduled',
        payment_status='pending' if gross > Decimal('0.00') else 'not_required',
        gross_amount=gross,
        platform_fee_amount=platform_fee,
        therapist_net_amount=therapist_net,
    )

    if gross <= Decimal('0.00'):
        session.refresh_from_db()
        notify_therapist_and_client(session)
        return session, None

    payment_tx = TherapyPaymentTransaction.objects.create(
        session=session,
        user=user,
        therapist=therapist,
        provider=provider,
        phone_number=normalized_phone,
        gross_amount=gross,
        platform_fee_amount=platform_fee,
        therapist_net_amount=therapist_net,
        status='initiated',
        external_reference=reference,
    )

    if auto_confirm:
        settle_booking_payment(
            payment_tx,
            external_reference=reference,
            mpesa_receipt=f'MP{uuid.uuid4().hex[:8].upper()}',
            payload={'mode': 'escrow_settlement', 'provider': provider},
        )
        session.refresh_from_db()
        payment_tx.refresh_from_db()

    return session, payment_tx


@transaction.atomic
def release_session_funds(session):
    """Release escrow funds to therapist available_balance once the session is completed."""
    locked_session = TherapySession.objects.select_for_update().select_related('therapist', 'user').get(pk=session.pk)
    if locked_session.payment_status == 'released':
        return False

    locked_session.status = 'completed'
    if not locked_session.room_ended_at:
        locked_session.room_ended_at = timezone.now()
    if locked_session.payment_status == 'paid' and locked_session.therapist_net_amount > Decimal('0.00'):
        wallet = get_or_create_therapist_wallet(locked_session.therapist)
        release_amount = min(locked_session.therapist_net_amount, wallet.pending_balance)
        TherapistWallet.objects.filter(pk=wallet.pk).update(
            pending_balance=F('pending_balance') - release_amount,
            available_balance=F('available_balance') + release_amount,
            total_earned=F('total_earned') + release_amount,
        )
        WalletTransaction.objects.create(
            wallet=wallet,
            session=locked_session,
            tx_type='escrow_release',
            gross_amount=locked_session.gross_amount,
            platform_fee_amount=locked_session.platform_fee_amount,
            net_amount=release_amount,
            description=f'Funds released for completed session #{locked_session.id}',
        )
        locked_session.payment_status = 'released'

    locked_session.save(update_fields=['status', 'payment_status', 'room_ended_at'])
    return True


@transaction.atomic
def request_therapist_payout(wallet, amount, payout_phone=''):
    """Deduct available balance for M-Pesa B2C / PayHero payout."""
    locked_wallet = TherapistWallet.objects.select_for_update().get(pk=wallet.pk)
    payout_amount = Decimal(amount).quantize(Decimal('0.01'))
    if payout_amount <= Decimal('0.00') or payout_amount > locked_wallet.available_balance:
        raise ValueError('Insufficient available wallet balance for this payout.')

    normalized = normalize_kenyan_phone(payout_phone or locked_wallet.payout_phone)
    if not normalized:
        raise ValueError('Enter a valid Kenyan M-Pesa phone number (e.g., 0712345678 or 254712345678).')

    TherapistWallet.objects.filter(pk=locked_wallet.pk).update(
        available_balance=F('available_balance') - payout_amount,
        total_withdrawn=F('total_withdrawn') + payout_amount,
        payout_phone=normalized,
    )
    WalletTransaction.objects.create(
        wallet=locked_wallet,
        tx_type='payout',
        gross_amount=payout_amount,
        platform_fee_amount=Decimal('0.00'),
        net_amount=payout_amount,
        description=f'M-Pesa payout requested to {normalized}',
    )
    locked_wallet.refresh_from_db()
    return locked_wallet


def process_gateway_callback(provider, payload):
    """Unified webhook processor ready for PayHero and Safaricom Daraja STK callbacks."""
    data = payload if isinstance(payload, dict) else {}
    reference = (
        data.get('external_reference')
        or data.get('CheckoutRequestID')
        or data.get('reference')
        or ''
    )
    if not reference:
        body = data.get('Body', {}).get('stkCallback', {})
        reference = body.get('CheckoutRequestID', '')

    if not reference:
        return None, False

    tx = TherapyPaymentTransaction.objects.filter(external_reference=reference).first()
    if not tx:
        return None, False

    result_code = data.get('ResultCode')
    if result_code is None:
        result_code = data.get('Body', {}).get('stkCallback', {}).get('ResultCode')
    status_str = str(data.get('status', '')).lower()
    is_success = result_code in (0, '0') or status_str in ('success', 'completed', 'paid')

    if is_success:
        receipt = data.get('mpesa_receipt') or data.get('MpesaReceiptNumber') or ''
        return settle_booking_payment(tx, external_reference=reference, mpesa_receipt=receipt, payload=data)

    tx.status = 'failed'
    tx.callback_payload = data
    tx.save(update_fields=['status', 'callback_payload'])
    return tx, False
