from django.core.cache import cache
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.notifications.models import Notification

from .models import TherapistConversation, TherapistMessage


MESSAGE_MAX_LENGTH = 2000
MESSAGE_RATE_LIMIT = 20
MESSAGE_RATE_WINDOW_SECONDS = 60


class MessageRateLimitExceeded(Exception):
    pass


def consume_message_rate_limit(user_id):
    key = f'counsellor-message-global-rate:{user_id}'
    if cache.add(key, 1, timeout=MESSAGE_RATE_WINDOW_SECONDS):
        return False
    try:
        return cache.incr(key) > 60
    except ValueError:
        return False


def mark_messages_read(conversation, user):
    conversation.messages.filter(
        read_at__isnull=True,
    ).exclude(
        sender=user,
    ).update(read_at=timezone.now())


def serialize_messages(conversation, viewer, limit=100):
    recent = list(
        conversation.messages.select_related('sender').order_by('-created_at')[:limit]
    )
    recent.reverse()
    return [
        {
            'id': message.id,
            'sender_id': message.sender_id,
            'sender_name': message.sender.display_title,
            'is_mine': message.sender_id == viewer.id,
            'body': message.body,
            'created_at': message.created_at.isoformat(),
            'read': message.read_at is not None,
        }
        for message in recent
    ]


@transaction.atomic
def create_conversation_message(conversation, sender, body):
    conversation = TherapistConversation.objects.select_for_update().get(pk=conversation.pk)
    now = timezone.now()
    therapist_user = conversation.therapist.user
    if sender.id == conversation.client_id:
        recipient = therapist_user
        rate_started_field = 'client_rate_started_at'
        rate_count_field = 'client_rate_count'
        title = 'New counselling enquiry'
        message = 'A client sent you a message. Open Messages to view and reply.'
        link = reverse('professional_portal:messages_thread', args=[conversation.id])
    elif sender.id == conversation.therapist.user_id:
        recipient = conversation.client
        rate_started_field = 'therapist_rate_started_at'
        rate_count_field = 'therapist_rate_count'
        title = f'{conversation.therapist.name} replied'
        message = 'Your counsellor sent you a message.'
        link = f"{reverse('therapists:therapists')}?message_counsellor={conversation.therapist_id}"
    else:
        raise PermissionError('Only the conversation participants can send messages.')

    if recipient is None:
        raise ValueError('The conversation counsellor has no registered account.')
    window_started_at = getattr(conversation, rate_started_field)
    message_count = getattr(conversation, rate_count_field)
    if window_started_at and (now - window_started_at).total_seconds() < MESSAGE_RATE_WINDOW_SECONDS:
        if message_count >= MESSAGE_RATE_LIMIT:
            raise MessageRateLimitExceeded
    else:
        window_started_at = now
        message_count = 0
    setattr(conversation, rate_started_field, window_started_at)
    setattr(conversation, rate_count_field, message_count + 1)

    sent = TherapistMessage.objects.create(
        conversation=conversation,
        sender=sender,
        body=body,
    )
    conversation.updated_at = sent.created_at
    conversation.save(update_fields=[
        'updated_at',
        rate_started_field,
        rate_count_field,
    ])
    Notification.objects.create(
        user=recipient,
        type='message',
        title=title,
        message=message,
        link=link,
        icon='chat-dots',
    )
    cache.delete(f'ctx_notifs_{recipient.pk}')
    return sent
