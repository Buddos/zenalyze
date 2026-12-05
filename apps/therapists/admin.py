from django.contrib import admin
from .models import (
    Therapist,
    TherapistWallet,
    TherapyPaymentTransaction,
    TherapyResource,
    TherapySession,
    WalletTransaction,
)


@admin.register(Therapist)
class TherapistAdmin(admin.ModelAdmin):
    list_display = (
        'name', 'specialization', 'email', 'phone', 'experience_years',
        'consultation_fee', 'platform_fee_rate', 'is_verified', 'is_featured', 'is_active',
    )
    list_filter = ('is_verified', 'is_featured', 'is_active')
    search_fields = ('name', 'specialization', 'email', 'phone', 'credentials')


@admin.register(TherapistWallet)
class TherapistWalletAdmin(admin.ModelAdmin):
    list_display = ('therapist', 'currency', 'available_balance', 'pending_balance', 'total_earned', 'total_withdrawn', 'payout_phone', 'updated_at')
    search_fields = ('therapist__name', 'payout_phone')


@admin.register(TherapySession)
class TherapySessionAdmin(admin.ModelAdmin):
    list_display = (
        'user', 'therapist', 'session_date', 'session_time', 'duration_minutes',
        'status', 'payment_status', 'gross_amount', 'platform_fee_amount', 'therapist_net_amount', 'created_at',
    )
    list_filter = ('status', 'payment_status', 'session_date')
    search_fields = ('user__username', 'therapist__name', 'notes')


@admin.register(TherapyPaymentTransaction)
class TherapyPaymentTransactionAdmin(admin.ModelAdmin):
    list_display = ('external_reference', 'user', 'therapist', 'provider', 'gross_amount', 'platform_fee_amount', 'therapist_net_amount', 'status', 'paid_at')
    list_filter = ('provider', 'status')
    search_fields = ('external_reference', 'mpesa_receipt', 'phone_number', 'user__username', 'therapist__name')


@admin.register(WalletTransaction)
class WalletTransactionAdmin(admin.ModelAdmin):
    list_display = ('wallet', 'tx_type', 'gross_amount', 'platform_fee_amount', 'net_amount', 'created_at')
    list_filter = ('tx_type',)
    search_fields = ('wallet__therapist__name', 'description')


@admin.register(TherapyResource)
class TherapyResourceAdmin(admin.ModelAdmin):
    list_display = ('title', 'category', 'resource_type', 'is_active', 'created_at')
    list_filter = ('category', 'resource_type', 'is_active')
    search_fields = ('title', 'description', 'url')
