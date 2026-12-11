from django.db import models
from django.conf import settings
from django.utils import timezone
from django.core.validators import FileExtensionValidator


class MediaAsset(models.Model):
    TYPE_CHOICES = [
        ('image', 'Image'),
        ('video', 'Video'),
        ('audio', 'Audio'),
    ]
    PROCESSING_CHOICES = [
        ('uploading', 'Uploading'),
        ('processing', 'Processing'),
        ('ready', 'Ready'),
        ('failed', 'Failed'),
    ]

    asset_type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    file = models.FileField(
        upload_to='media-assets/%Y/%m/',
        blank=True,
        validators=[FileExtensionValidator(allowed_extensions=[
            'jpg', 'jpeg', 'png', 'gif', 'webp', 'mp4', 'webm', 'ogv', 'mov', 'mp3', 'm4a', 'ogg', 'wav',
        ])],
    )
    file_data = models.BinaryField(blank=True, null=True)
    content_type = models.CharField(max_length=100, blank=True)
    original_filename = models.CharField(max_length=255, blank=True)
    thumbnail = models.ImageField(upload_to='media-assets/thumbnails/%Y/%m/', blank=True)
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='uploaded_media')
    processing_status = models.CharField(max_length=12, choices=PROCESSING_CHOICES, default='ready')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f'{self.get_asset_type_display()}: {self.original_filename or self.file.name}'

    @property
    def media_url(self):
        if self.file_data:
            return f'/community/media/{self.pk}/'
        if self.file:
            return self.file.url
        return ''


class PostMedia(models.Model):
    post = models.ForeignKey('CommunityPost', on_delete=models.CASCADE, related_name='media_items')
    media_asset = models.ForeignKey(MediaAsset, on_delete=models.CASCADE, related_name='post_links')
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']
        constraints = [
            models.UniqueConstraint(fields=['post', 'position'], name='unique_post_media_position'),
        ]

class CommunityPost(models.Model):
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('hidden', 'Hidden'),
        ('deleted', 'Deleted'),
    ]
    MODERATION_STATUS_CHOICES = [
        ('pending', 'Pending review'),
        ('visible', 'Visible'),
        ('removed', 'Removed'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='community_posts')
    title = models.CharField(max_length=255, blank=True)
    content = models.TextField(blank=True)
    category = models.CharField(max_length=100, default='General')
    is_anonymous = models.BooleanField(default=False)
    is_pinned = models.BooleanField(default=False)
    is_reported = models.BooleanField(default=False)
    report_count = models.IntegerField(default=0)
    likes_count = models.IntegerField(default=0)
    comments_count = models.IntegerField(default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')
    moderation_status = models.CharField(max_length=12, choices=MODERATION_STATUS_CHOICES, default='visible')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_pinned', '-created_at']

    def __str__(self):
        return self.title or f'Post by {self.user.username}'

    @property
    def author_display(self):
        if self.is_anonymous:
            return "Anonymous"
        return self.user.display_title


class PostComment(models.Model):
    post = models.ForeignKey(CommunityPost, on_delete=models.CASCADE, related_name='comments')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='post_comments')
    content = models.TextField()
    is_anonymous = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"Comment on {self.post.title}"

    @property
    def author_display(self):
        if self.is_anonymous:
            return "Anonymous"
        return self.user.display_title


class PostLike(models.Model):
    post = models.ForeignKey(CommunityPost, on_delete=models.CASCADE, related_name='likes')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='post_likes')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('post', 'user')

    def __str__(self):
        return f"{self.user.username} likes {self.post.title}"


class CommunityMessage(models.Model):
    TYPE_CHOICES = [
        ('text', 'Text'),
        ('image', 'Image'),
        ('emoji', 'Emoji'),
        ('system', 'System'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='community_messages')
    message = models.TextField()
    message_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='text')
    image_url = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"{self.user.username}: {self.message[:30]}"


class AnonymousChatSession(models.Model):
    STATUS_CHOICES = [
        ('waiting', 'Waiting'),
        ('active', 'Active'),
        ('ended', 'Ended'),
    ]

    session_code = models.CharField(max_length=32, unique=True)
    participant1 = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='anon_sessions_1')
    participant2 = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='anon_sessions_2')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='waiting')
    topic = models.CharField(max_length=80, default='General Support', blank=True)
    participant1_topics = models.JSONField(default=list, blank=True)
    participant2_topics = models.JSONField(default=list, blank=True)
    participant1_support_preference = models.CharField(max_length=24, default='open')
    participant2_support_preference = models.CharField(max_length=24, default='open')
    participant1_typing_at = models.DateTimeField(null=True, blank=True)
    participant2_typing_at = models.DateTimeField(null=True, blank=True)
    participant1_public_key = models.TextField(blank=True, default='')
    participant2_public_key = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    last_activity_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Anon Session {self.session_code} ({self.status})"


class AnonymousMessage(models.Model):
    session = models.ForeignKey(AnonymousChatSession, on_delete=models.CASCADE, related_name='messages')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    message_ciphertext = models.TextField()
    is_anonymous = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"Msg in {self.session.session_code}"


class AIChatMessage(models.Model):
    ROLE_CHOICES = [
        ('user', 'User'),
        ('assistant', 'Assistant'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='ai_chats')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='user')
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"{self.role}: {self.message[:30]}"


class ChatBlacklist(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='chat_blacklist',
    )
    category = models.CharField(max_length=50, default='hate_speech')
    reason = models.CharField(max_length=255)
    triggered_message = models.TextField(blank=True)
    offense_count = models.PositiveIntegerField(default=1)
    severity_score = models.PositiveIntegerField(default=50)
    suspended_until = models.DateTimeField(null=True, blank=True)
    is_permanent = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='reviewed_chat_blacklists',
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    admin_notes = models.TextField(blank=True)
    blacklisted_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-blacklisted_at']

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from django.core.cache import cache
        cache.delete(f'user_suspended_{self.user_id}')

    def delete(self, *args, **kwargs):
        uid = self.user_id
        res = super().delete(*args, **kwargs)
        from django.core.cache import cache
        cache.delete(f'user_suspended_{uid}')
        return res

    def is_currently_suspended(self):
        if not self.is_active:
            return False
        if self.is_permanent:
            return True
        if self.suspended_until:
            if timezone.now() < self.suspended_until:
                return True
            self.is_active = False
            self.save(update_fields=['is_active'])
            return False
        return True

    def remaining_duration_label(self):
        if self.is_permanent or not self.suspended_until:
            return 'Permanent (Admin Review Required)'
        seconds = max(0, int((self.suspended_until - timezone.now()).total_seconds()))
        if seconds == 0:
            return 'Expired'
        total_minutes = (seconds + 59) // 60
        hours, minutes = divmod(total_minutes, 60)
        if hours and minutes:
            return f'{hours} hour{"s" if hours != 1 else ""} {minutes} minute{"s" if minutes != 1 else ""}'
        if hours:
            return f'{hours} hour{"s" if hours != 1 else ""}'
        return f'{minutes} minute{"s" if minutes != 1 else ""}'

    def __str__(self):
        if not self.is_active:
            state = 'Lifted'
        elif self.is_permanent:
            state = 'Permanent Block'
        else:
            state = f'Suspended ({self.remaining_duration_label()})'
        return f"{self.user.username} ({state}: {self.category})"


class CommunityBlock(models.Model):
    blocker = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='community_blocks_created',
    )
    blocked_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='community_blocks_received',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['blocker', 'blocked_user'], name='unique_community_user_block'),
        ]

    def __str__(self):
        return f'{self.blocker_id} blocks {self.blocked_user_id}'


class PostBookmark(models.Model):
    post = models.ForeignKey(CommunityPost, on_delete=models.CASCADE, related_name='bookmarks')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='community_bookmarks')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['post', 'user'], name='unique_community_post_bookmark'),
        ]


class AnonymousChatReport(models.Model):
    session = models.ForeignKey(
        AnonymousChatSession,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='reports',
    )
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='anonymous_chat_reports',
    )
    reported_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='anonymous_chat_reports_received',
    )
    reason = models.CharField(max_length=100)
    details = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'Anonymous chat report by {self.reporter_id}'


class GroupCounsellingSession(models.Model):
    CATEGORY_CHOICES = [
        ('stress_management', 'Stress Management'),
        ('anxiety_support', 'Anxiety Support'),
        ('depression_support', 'Depression Support'),
        ('relationships', 'Relationship and Family Challenges'),
        ('grief_loss', 'Grief and Loss'),
        ('self_esteem', 'Self-Esteem and Confidence'),
        ('student_wellbeing', 'University Student Wellbeing'),
        ('emotional_regulation', 'Emotional Regulation'),
        ('personal_development', 'Personal Development'),
    ]
    FORMAT_CHOICES = [
        ('virtual', 'Virtual'),
        ('physical', 'In person'),
    ]
    STATUS_CHOICES = [
        ('scheduled', 'Scheduled'),
        ('cancelled', 'Cancelled'),
        ('completed', 'Completed'),
    ]

    title = models.CharField(max_length=200)
    description = models.TextField()
    category = models.CharField(max_length=40, choices=CATEGORY_CHOICES)
    facilitator = models.ForeignKey(
        'therapists.Therapist',
        on_delete=models.PROTECT,
        related_name='group_counselling_sessions',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='created_group_counselling_sessions',
    )
    starts_at = models.DateTimeField()
    duration_minutes = models.PositiveSmallIntegerField(default=60)
    capacity = models.PositiveSmallIntegerField(default=12)
    session_format = models.CharField(max_length=10, choices=FORMAT_CHOICES)
    venue = models.CharField(max_length=255, blank=True)
    virtual_meeting_url = models.URLField(max_length=500, blank=True)
    resources = models.TextField(blank=True, help_text='Optional resource links, one per line.')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='scheduled')
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    registration_deadline = models.DateTimeField(null=True, blank=True)
    room_started_at = models.DateTimeField(null=True, blank=True)
    start_reminder_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['starts_at']

    def __str__(self):
        return self.title

    @property
    def registration_closes_at(self):
        return self.registration_deadline or self.starts_at

    def registration_is_open(self, now=None):
        now = now or timezone.now()
        return (
            self.status == 'scheduled'
            and now < self.registration_closes_at
            and now < self.starts_at
        )

    @property
    def registered_count(self):
        prefetched_registrations = getattr(self, '_prefetched_objects_cache', {}).get('registrations')
        if prefetched_registrations is not None:
            return sum(
                registration.status in ('registered', 'attended')
                for registration in prefetched_registrations
            )
        return self.registrations.filter(status__in=['registered', 'attended']).count()

    @property
    def is_full(self):
        return self.registered_count >= self.capacity


class GroupCounsellingRegistration(models.Model):
    STATUS_CHOICES = [
        ('registered', 'Registered'),
        ('cancelled', 'Cancelled'),
        ('attended', 'Attended'),
        ('absent', 'Absent'),
    ]

    session = models.ForeignKey(
        GroupCounsellingSession,
        on_delete=models.CASCADE,
        related_name='registrations',
    )
    participant = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='group_counselling_registrations',
    )
    attendee_name = models.CharField(max_length=150, blank=True, default='')
    attendee_email = models.EmailField(max_length=254, blank=True, default='')
    anonymous_to_participants = models.BooleanField(default=False)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='registered')
    private_feedback = models.TextField(blank=True)
    room_joined_at = models.DateTimeField(null=True, blank=True)
    admitted_at = models.DateTimeField(null=True, blank=True)
    start_reminder_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(fields=['session', 'participant'], name='unique_group_counselling_registration'),
        ]
