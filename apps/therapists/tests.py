from decimal import Decimal
import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.notifications.models import Notification
from .models import (
    Therapist,
    TherapistWallet,
    TherapyPaymentTransaction,
    TherapySession,
    WalletTransaction,
)
from .payments import create_booking_with_payment


User = get_user_model()


class TherapistBookingAndWalletTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username='client_jane',
            email='jane@example.test',
            password='safe-password-123',
        )
        self.therapist_user = User.objects.create_user(
            username='dr_amara',
            email='amara@example.test',
            password='safe-password-123',
            role='therapist',
        )
        self.therapist = Therapist.objects.create(
            user=self.therapist_user,
            name='Dr. Amara Ochieng',
            specialization='Cognitive Behavioral Therapy',
            email='amara@example.test',
            phone='0712345678',
            consultation_fee=Decimal('2500.00'),
            platform_fee_rate=Decimal('12.00'),
            is_verified=True,
            is_active=True,
        )

    def test_fee_split_calculation(self):
        gross, platform_fee, net = self.therapist.calculate_fee_split()
        self.assertEqual(gross, Decimal('2500.00'))
        self.assertEqual(platform_fee, Decimal('300.00'))
        self.assertEqual(net, Decimal('2200.00'))

    def test_booking_credits_therapist_escrow_wallet_and_notifies_therapist(self):
        self.client.force_login(self.client_user)
        response = self.client.post(reverse('therapists:book_session'), {
            'therapist_id': self.therapist.id,
            'session_date': '2026-12-15',
            'session_time': '14:30',
            'payment_provider': 'payhero',
            'payment_phone': '0712345678',
            'notes': 'Stress and sleep support',
        })
        self.assertRedirects(response, reverse('therapists:therapists'))

        session = TherapySession.objects.get(user=self.client_user, therapist=self.therapist)
        self.assertEqual(session.payment_status, 'paid')
        self.assertEqual(session.gross_amount, Decimal('2500.00'))
        self.assertEqual(session.platform_fee_amount, Decimal('300.00'))
        self.assertEqual(session.therapist_net_amount, Decimal('2200.00'))
        self.assertIsNotNone(session.therapist_notified_at)

        tx = TherapyPaymentTransaction.objects.get(session=session)
        self.assertEqual(tx.status, 'completed')
        self.assertEqual(tx.phone_number, '254712345678')

        wallet = TherapistWallet.objects.get(therapist=self.therapist)
        self.assertEqual(wallet.pending_balance, Decimal('2200.00'))
        self.assertEqual(wallet.available_balance, Decimal('0.00'))

        self.assertTrue(
            Notification.objects.filter(
                user=self.therapist_user,
                title__icontains='New Paid Booking',
            ).exists()
        )
        self.assertTrue(
            Notification.objects.filter(
                user=self.client_user,
                title__icontains='Session Confirmed',
            ).exists()
        )

    def test_therapist_can_complete_session_release_funds_and_request_payout(self):
        session, _ = create_booking_with_payment(
            user=self.client_user,
            therapist=self.therapist,
            session_date='2026-12-16',
            provider='daraja',
            phone_number='0722000111',
            auto_confirm=True,
        )

        # Unrelated client cannot complete session
        self.client.force_login(self.client_user)
        forbidden = self.client.post(reverse('therapists:complete_session', args=[session.id]))
        self.assertEqual(forbidden.status_code, 403)

        # Assigned therapist completes session -> funds move from pending to available
        self.client.force_login(self.therapist_user)
        complete_res = self.client.post(reverse('therapists:complete_session', args=[session.id]))
        self.assertRedirects(complete_res, reverse('therapists:wallet'))

        session.refresh_from_db()
        wallet = TherapistWallet.objects.get(therapist=self.therapist)
        self.assertEqual(session.status, 'completed')
        self.assertEqual(session.payment_status, 'released')
        self.assertEqual(wallet.pending_balance, Decimal('0.00'))
        self.assertEqual(wallet.available_balance, Decimal('2200.00'))
        self.assertEqual(wallet.total_earned, Decimal('2200.00'))

        # Therapist requests M-Pesa payout of KES 1,000
        payout_res = self.client.post(reverse('therapists:request_payout'), {
            'amount': '1000.00',
            'payout_phone': '0712345678',
        })
        self.assertRedirects(payout_res, reverse('therapists:wallet'))

        wallet.refresh_from_db()
        self.assertEqual(wallet.available_balance, Decimal('1200.00'))
        self.assertEqual(wallet.total_withdrawn, Decimal('1000.00'))
        self.assertEqual(WalletTransaction.objects.filter(wallet=wallet, tx_type='payout').count(), 1)

    def test_payhero_daraja_webhook_settles_pending_transaction_idempotently(self):
        session, tx = create_booking_with_payment(
            user=self.client_user,
            therapist=self.therapist,
            session_date='2026-12-20',
            provider='daraja',
            phone_number='0712345678',
            auto_confirm=False,
        )
        self.assertEqual(tx.status, 'initiated')

        webhook_url = reverse('therapists:payment_webhook', args=['daraja'])
        payload = {
            'Body': {
                'stkCallback': {
                    'CheckoutRequestID': tx.external_reference,
                    'ResultCode': 0,
                }
            },
            'MpesaReceiptNumber': 'UBK12345XY',
        }
        res1 = self.client.post(webhook_url, data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res1.status_code, 200)
        self.assertTrue(res1.json()['settled_to_wallet'])

        # Second callback for same reference is idempotent
        res2 = self.client.post(webhook_url, data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res2.status_code, 200)
        self.assertFalse(res2.json()['settled_to_wallet'])

        wallet = TherapistWallet.objects.get(therapist=self.therapist)
        self.assertEqual(wallet.pending_balance, Decimal('2200.00'))
        session.refresh_from_db()
        self.assertEqual(session.payment_status, 'paid')
