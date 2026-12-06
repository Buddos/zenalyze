from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone


class Therapist(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='therapist_profile',
    )
    name = models.CharField(max_length=255)
    specialization = models.CharField(max_length=255, blank=True)
    bio = models.TextField(blank=True)
    email = models.EmailField(blank=True, null=True)
    phone = models.CharField(max_length=50, blank=True)
    whatsapp = models.CharField(max_length=50, blank=True)
    website = models.CharField(max_length=255, blank=True)
    profile_image = models.CharField(max_length=500, blank=True)
    credentials = models.TextField(blank=True)
    experience_years = models.IntegerField(default=0)
    languages_spoken = models.CharField(max_length=255, blank=True, default='English, Swahili')
    consultation_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    platform_fee_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('12.00'),
        help_text='Zenalyze platform fee percentage (e.g., 12.00 = 12%).',
    )
    is_verified = models.BooleanField(default=False)
    is_featured = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    display_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_featured', 'display_order', 'name']

    def __str__(self):
        return self.name

    def calculate_fee_split(self, gross_amount=None):
        """Return (gross_amount, platform_fee_amount, therapist_net_amount) in KES."""
        gross = Decimal(gross_amount if gross_amount is not None else self.consultation_fee or 0)
        gross = gross.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if gross <= Decimal('0.00'):
            return Decimal('0.00'), Decimal('0.00'), Decimal('0.00')
        rate = (self.platform_fee_rate or Decimal('12.00')) / Decimal('100')
        platform_fee = (gross * rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        therapist_net = (gross - platform_fee).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return gross, platform_fee, therapist_net

    @property
    def fee_split_preview(self):
        gross, platform_fee, therapist_net = self.calculate_fee_split()
        return {
            'gross': gross,
            'platform_fee': platform_fee,
            'therapist_net': therapist_net,
            'fee_rate': self.platform_fee_rate,
        }


class TherapistWallet(models.Model):
    therapist = models.OneToOneField(
        Therapist,
        on_delete=models.CASCADE,
        related_name='wallet',
    )
    currency = models.CharField(max_length=10, default='KES')
    available_balance = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    pending_balance = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    total_earned = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    total_withdrawn = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    payout_phone = models.CharField(max_length=30, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.therapist.name} Wallet ({self.currency} {self.available_balance})"


class TherapySession(models.Model):
    STATUS_CHOICES = [
        ('scheduled', 'Scheduled'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
    ]
    PAYMENT_STATUS_CHOICES = [
        ('unpaid', 'Unpaid'),
        ('pending', 'Payment Pending'),
        ('paid', 'Paid (Escrow)'),
        ('released', 'Paid & Released'),
        ('refunded', 'Refunded'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='therapy_sessions')
    therapist = models.ForeignKey(Therapist, on_delete=models.CASCADE, related_name='sessions')
    session_date = models.DateField()
    session_time = models.TimeField(null=True, blank=True)
    duration_minutes = models.IntegerField(default=50)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='scheduled')
    payment_status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default='unpaid')
    gross_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    platform_fee_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    therapist_net_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    therapist_notified_at = models.DateTimeField(null=True, blank=True)
    room_code = models.CharField(max_length=32, unique=True, null=True, blank=True)
    room_ended_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-session_date', '-created_at']

    def save(self, *args, **kwargs):
        if not self.room_code:
            self.room_code = uuid.uuid4().hex[:16]
        super().save(*args, **kwargs)

    @property
    def room_url(self):
        return f'/therapy/room/{self.room_code}/' if self.room_code else ''

    @property
    def scheduled_start_dt(self):
        start_time = self.session_time or time(0, 0)
        naive_dt = datetime.combine(self.session_date, start_time)
        return timezone.make_aware(naive_dt, timezone.get_current_timezone())

    @property
    def scheduled_end_dt(self):
        if not self.session_time:
            return self.scheduled_start_dt + timedelta(hours=24)
        return self.scheduled_start_dt + timedelta(minutes=max(15, int(self.duration_minutes or 50)))

    def room_access_state(self, now=None):
        now = now or timezone.now()
        if self.status in ('completed', 'cancelled') or self.room_ended_at is not None:
            return 'ended'
        if now < self.scheduled_start_dt:
            return 'upcoming'
        if now >= self.scheduled_end_dt:
            return 'ended'
        return 'live'

    def __str__(self):
        return f"{self.user.username} with {self.therapist.name} on {self.session_date}"


class TherapyRoomSignal(models.Model):
    session = models.ForeignKey(TherapySession, on_delete=models.CASCADE, related_name='room_signals')
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='therapy_room_signals')
    signal_type = models.CharField(max_length=20)  # offer, answer, ice, media_state, chat, presence, end
    payload = models.TextField(blank=True, default='{}')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']


class TherapyPaymentTransaction(models.Model):
    PROVIDER_CHOICES = [
        ('payhero', 'PayHero M-Pesa'),
        ('daraja', 'Safaricom Daraja STK'),
        ('instant_checkout', 'Instant Escrow Checkout'),
    ]
    STATUS_CHOICES = [
        ('initiated', 'Initiated'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
        ('refunded', 'Refunded'),
    ]

    session = models.OneToOneField(
        TherapySession,
        on_delete=models.CASCADE,
        related_name='payment_transaction',
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='therapy_payments')
    therapist = models.ForeignKey(Therapist, on_delete=models.CASCADE, related_name='payment_transactions')
    provider = models.CharField(max_length=30, choices=PROVIDER_CHOICES, default='payhero')
    phone_number = models.CharField(max_length=25, blank=True)
    gross_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    platform_fee_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    therapist_net_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='initiated')
    external_reference = models.CharField(max_length=120, blank=True, db_index=True)
    mpesa_receipt = models.CharField(max_length=80, blank=True)
    callback_payload = models.JSONField(default=dict, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.provider} {self.status} KES {self.gross_amount} ({self.external_reference or self.id})"


class WalletTransaction(models.Model):
    TX_TYPE_CHOICES = [
        ('escrow_credit', 'Booking Escrow Credit'),
        ('escrow_release', 'Session Completed Release'),
        ('payout', 'Therapist Payout'),
        ('refund_debit', 'Refund Debit'),
    ]

    wallet = models.ForeignKey(TherapistWallet, on_delete=models.CASCADE, related_name='transactions')
    session = models.ForeignKey(TherapySession, null=True, blank=True, on_delete=models.SET_NULL, related_name='wallet_transactions')
    tx_type = models.CharField(max_length=25, choices=TX_TYPE_CHOICES)
    gross_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    platform_fee_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    net_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    description = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.wallet.therapist.name} - {self.tx_type}: KES {self.net_amount}"


class TherapyResource(models.Model):
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=100, default='General')
    url = models.CharField(max_length=500, blank=True)
    resource_type = models.CharField(max_length=50, default='article')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title
