import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class WellnessInsight(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='wellness_ai_insights',
    )
    fingerprint = models.CharField(max_length=64)
    category = models.CharField(max_length=40)
    insight_type = models.CharField(max_length=60, default='observation')
    title = models.CharField(max_length=180)
    description = models.TextField()
    period_start = models.DateField()
    period_end = models.DateField()
    evidence = models.JSONField(default=dict)
    data_sufficiency = models.JSONField(default=dict)
    recommended_next_step = models.TextField(blank=True)
    engine_version = models.CharField(max_length=40, default='1')
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)
    is_dismissed = models.BooleanField(default=False)

    class Meta:
        ordering = ('-created_at',)
        constraints = [
            models.UniqueConstraint(
                fields=('user', 'fingerprint', 'period_start', 'period_end'),
                name='uniq_user_wellness_insight_period',
            ),
        ]
        indexes = [
            models.Index(fields=('user', 'is_dismissed', '-created_at')),
            models.Index(fields=('user', 'period_start', 'period_end')),
        ]


class WellbeingFlag(models.Model):
    SUPPORT_CHOICES = (
        ('normal', 'Normal support'),
        ('monitor', 'Monitor'),
        ('support_suggested', 'Professional support suggested'),
        ('urgent', 'Urgent human support'),
    )
    STATUS_CHOICES = (
        ('open', 'Open'),
        ('reviewed', 'Reviewed'),
        ('resolved', 'Resolved'),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='wellness_ai_flags',
    )
    support_category = models.CharField(max_length=24, choices=SUPPORT_CHOICES)
    reason = models.TextField()
    supporting_evidence = models.JSONField(default=dict)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='open')
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('-created_at',)
        indexes = [
            models.Index(fields=('user', 'status', '-created_at')),
        ]


class SupportRecommendation(models.Model):
    TYPE_CHOICES = (
        ('exercise', 'Guided exercise'),
        ('breathing', 'Breathing practice'),
        ('mindfulness', 'Mindfulness activity'),
        ('journaling', 'Journaling prompt'),
        ('goal', 'Wellness goal'),
        ('routine', 'Healthy routine'),
        ('counsellor', 'Counsellor discovery'),
        ('group_counselling', 'Group counselling'),
        ('resource', 'Mental wellness resource'),
    )
    STATUS_CHOICES = (
        ('suggested', 'Suggested'),
        ('completed', 'Completed'),
        ('dismissed', 'Dismissed'),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='wellness_ai_recommendations',
    )
    fingerprint = models.CharField(max_length=64)
    recommendation_type = models.CharField(max_length=24, choices=TYPE_CHOICES)
    title = models.CharField(max_length=180)
    description = models.TextField()
    reason = models.TextField()
    related_activity = models.ForeignKey(
        'wellness.Exercise',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='ai_recommendations',
    )
    related_group_session = models.ForeignKey(
        'community.GroupCounsellingSession',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='ai_recommendations',
    )
    evidence = models.JSONField(default=dict)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='suggested')
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('-created_at',)
        constraints = [
            models.UniqueConstraint(
                fields=('user', 'fingerprint'),
                name='uniq_user_support_recommendation',
            ),
        ]
        indexes = [
            models.Index(fields=('user', 'status', '-created_at')),
        ]


class AIConversation(models.Model):
    STATUS_CHOICES = (
        ('active', 'Active'),
        ('archived', 'Archived'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='wellness_ai_conversations',
    )
    title = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='active')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('-updated_at',)
        indexes = [
            models.Index(fields=('user', '-updated_at')),
        ]


class AIMessage(models.Model):
    SENDER_CHOICES = (
        ('user', 'User'),
        ('assistant', 'Assistant'),
    )
    RESPONSE_STATUS_CHOICES = (
        ('complete', 'Complete'),
        ('provider_unavailable', 'Provider unavailable'),
        ('safety_redirect', 'Safety redirect'),
    )

    conversation = models.ForeignKey(
        AIConversation,
        on_delete=models.CASCADE,
        related_name='messages',
    )
    sender = models.CharField(max_length=12, choices=SENDER_CHOICES)
    content = models.TextField()
    response_status = models.CharField(
        max_length=24,
        choices=RESPONSE_STATUS_CHOICES,
        default='complete',
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('created_at', 'pk')
        indexes = [
            models.Index(fields=('conversation', 'created_at')),
        ]


class AIConsent(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='wellness_ai_consents',
    )
    consent_type = models.CharField(max_length=50)
    granted = models.BooleanField(default=False)
    consent_version = models.CharField(max_length=32)
    granted_at = models.DateTimeField(null=True, blank=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('consent_type',)
        constraints = [
            models.UniqueConstraint(
                fields=('user', 'consent_type'),
                name='uniq_user_wellness_ai_consent',
            ),
        ]
        indexes = [
            models.Index(fields=('user', 'granted', 'consent_type')),
        ]

    def grant(self, version):
        self.granted = True
        self.consent_version = version
        self.granted_at = timezone.now()
        self.withdrawn_at = None

    def withdraw(self):
        self.granted = False
        self.withdrawn_at = timezone.now()


class AIModelRun(models.Model):
    STATUS_CHOICES = (
        ('started', 'Started'),
        ('succeeded', 'Succeeded'),
        ('failed', 'Failed'),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='wellness_ai_model_runs',
    )
    engine_name = models.CharField(max_length=80)
    engine_version = models.CharField(max_length=40, default='1')
    execution_status = models.CharField(
        max_length=12,
        choices=STATUS_CHOICES,
        default='started',
    )
    analysis_period = models.JSONField(default=dict)
    result_metadata = models.JSONField(default=dict, blank=True)
    error_details = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('-created_at',)
        indexes = [
            models.Index(fields=('user', 'engine_name', '-created_at')),
        ]


class AIActivityLog(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='wellness_ai_activity_logs',
    )
    event_type = models.CharField(max_length=40)
    object_id = models.CharField(max_length=64, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)
        indexes = [
            models.Index(fields=('user', '-created_at')),
            models.Index(fields=('event_type', '-created_at')),
        ]
