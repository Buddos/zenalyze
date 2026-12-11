from django.contrib import admin
from .models import (
    Therapist,
    TherapistWallet,
    TherapyPaymentTransaction,
    TherapyResource,
    TherapySession,
    WalletTransaction,
    ProfessionalAvailability,
    SessionNote,
    SessionNoteAudit,
    UserConsent,
    FollowUp,
)


@admin.register(Therapist)
class TherapistAdmin(admin.ModelAdmin):
    list_display = (
        'name', 'specialization', 'email', 'phone', 'experience_years',
        'professional_type', 'consultation_fee', 'platform_fee_rate', 'is_verified', 'is_featured', 'is_active',
    )
    list_filter = ('professional_type', 'is_verified', 'is_featured', 'is_active')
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


@admin.register(ProfessionalAvailability)
class ProfessionalAvailabilityAdmin(admin.ModelAdmin):
    list_display = ('therapist', 'session_duration_minutes', 'daily_limit', 'allows_virtual', 'allows_physical')


@admin.register(UserConsent)
class UserConsentAdmin(admin.ModelAdmin):
    list_display = ('client', 'therapist', 'consent_type', 'is_active', 'granted_at', 'revoked_at')
    list_filter = ('consent_type', 'is_active')


@admin.register(SessionNote)
class SessionNoteAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return False

    def has_view_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SessionNoteAudit)
class SessionNoteAuditAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return False

    def has_view_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(FollowUp)
class FollowUpAdmin(admin.ModelAdmin):
    list_display = ('therapist', 'client', 'due_at', 'is_completed', 'completed_at')
    list_filter = ('is_completed',)
