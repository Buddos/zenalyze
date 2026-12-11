from datetime import timedelta

from django.core.cache import cache
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.urls import reverse
from django.utils import timezone

from apps.community.models import GroupCounsellingRegistration, GroupCounsellingSession

from .models import Notification


@transaction.atomic
def dispatch_group_session_reminders():
    now = timezone.now()
    registered_participants = GroupCounsellingRegistration.objects.filter(
        session_id=OuterRef('pk'),
        status='registered',
    )
    sessions = list(
        GroupCounsellingSession.objects.select_for_update()
        .filter(
            status='scheduled',
            reminder_sent_at__isnull=True,
            starts_at__gt=now,
            starts_at__lte=now + timedelta(hours=24),
        )
        .filter(Exists(registered_participants))
    )
    for session in sessions:
        registrations = list(
            GroupCounsellingRegistration.objects.filter(
                session=session,
                status='registered',
            ).select_related('participant')
        )
        if not registrations:
            continue
        session.reminder_sent_at = now
        session.save(update_fields=['reminder_sent_at', 'updated_at'])
        start_label = timezone.localtime(session.starts_at).strftime('%b %d, %Y at %I:%M %p')
        link = (
            reverse('community:group_counselling_room', args=[session.id])
            if session.session_format == 'virtual'
            else reverse('community:group_counselling_detail', args=[session.id])
        )
        for registration in registrations:
            Notification.objects.create(
                user=registration.participant,
                type='reminder',
                title=f'Group session reminder: {session.title}',
                message=f'Your group counselling session starts within 24 hours, at {start_label}.',
                link=link,
                icon='alarm',
            )
            cache.delete(f'ctx_notifs_{registration.participant_id}')


@transaction.atomic
def dispatch_group_session_start_reminders(user):
    now = timezone.now()
    due_reminders = []
    registrations = list(
        GroupCounsellingRegistration.objects.select_for_update()
        .select_related('session')
        .filter(
            participant=user,
            status='registered',
            start_reminder_sent_at__isnull=True,
            session__status='scheduled',
            session__session_format='virtual',
            session__starts_at__lte=now,
            session__starts_at__gt=now - timedelta(hours=3),
        )
        .order_by('session__starts_at')
    )
    for registration in registrations:
        session = registration.session
        session_ends_at = session.starts_at + timedelta(minutes=session.duration_minutes)
        if registration.room_joined_at or now >= session_ends_at:
            registration.start_reminder_sent_at = now
            registration.save(update_fields=['start_reminder_sent_at', 'updated_at'])
            continue
        notification = Notification.objects.create(
            user=user,
            type='reminder',
            title=f'Your group session is starting: {session.title}',
            message='Your facilitator is ready. Open the room to join the session.',
            link=reverse('community:group_counselling_room', args=[session.id]),
            icon='alarm',
        )
        registration.start_reminder_sent_at = now
        registration.save(update_fields=['start_reminder_sent_at', 'updated_at'])
        due_reminders.append({
            'id': notification.id,
            'title': notification.title,
            'message': notification.message,
            'link': notification.link,
        })

    sessions = list(
        GroupCounsellingSession.objects.select_for_update()
        .filter(
            facilitator__user=user,
            status='scheduled',
            session_format='virtual',
            start_reminder_sent_at__isnull=True,
            starts_at__lte=now,
            starts_at__gt=now - timedelta(hours=3),
        )
        .order_by('starts_at')
    )
    for session in sessions:
        session_ends_at = session.starts_at + timedelta(minutes=session.duration_minutes)
        has_registered_participants = session.registrations.filter(status='registered').exists()
        if session.room_started_at or now >= session_ends_at or not has_registered_participants:
            session.start_reminder_sent_at = now
            session.save(update_fields=['start_reminder_sent_at', 'updated_at'])
            continue
        notification = Notification.objects.create(
            user=user,
            type='reminder',
            title=f'Your group session is starting: {session.title}',
            message='Your group room is ready. Open the room to welcome registered participants.',
            link=reverse('community:group_counselling_room', args=[session.id]),
            icon='alarm',
        )
        session.start_reminder_sent_at = now
        session.save(update_fields=['start_reminder_sent_at', 'updated_at'])
        due_reminders.append({
            'id': notification.id,
            'title': notification.title,
            'message': notification.message,
            'link': notification.link,
        })

    if due_reminders:
        cache.delete(f'ctx_notifs_{user.pk}')
    return due_reminders
