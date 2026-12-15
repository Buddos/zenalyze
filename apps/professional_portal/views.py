import json
import logging
from datetime import date, datetime, time
from itertools import islice
from urllib.parse import urlsplit

from cryptography.fernet import InvalidToken
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import URLValidator
from django.db import DatabaseError, transaction
from django.db.models import Count, OuterRef, Prefetch, Q, Subquery
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from apps.notifications.models import Notification
from apps.notifications.services import dispatch_group_session_reminders, dispatch_group_session_start_reminders
from apps.community.livekit import livekit_is_configured
from apps.community.models import GroupCounsellingRegistration, GroupCounsellingSession
from apps.therapists.encryption import decrypt_note, encrypt_note
from apps.therapists.models import (
    FollowUp,
    ProfessionalAvailability,
    SessionNote,
    SessionNoteAddendum,
    SessionNoteAudit,
    Therapist,
    TherapistConversation,
    TherapistMessage,
    TherapyResource,
    TherapySession,
    WalletTransaction,
)
from apps.therapists.messaging import (
    MESSAGE_MAX_LENGTH,
    MessageRateLimitExceeded,
    consume_message_rate_limit,
    create_conversation_message,
    mark_messages_read,
    serialize_messages,
)

logger = logging.getLogger(__name__)
SESSION_NOTE_FIELDS = (
    ('presenting_concerns', 'Presenting concerns'),
    ('client_observations', 'Client observations'),
    ('discussion_summary', 'Discussion summary'),
    ('interventions', 'Interventions'),
    ('client_response', 'Client response'),
    ('progress', 'Progress since previous sessions'),
    ('risk_safety', 'Risk and safety'),
    ('recommendations', 'Recommendations and resources'),
    ('action_plan', 'Agreed action plan'),
    ('subjective', 'SOAP - Subjective'),
    ('objective', 'SOAP - Objective'),
    ('assessment', 'SOAP - Assessment'),
    ('plan', 'SOAP - Plan'),
)
SESSION_NOTE_FIELD_KEYS = tuple(field for field, _ in SESSION_NOTE_FIELDS)


def _professional_user(request):
    user = request.user
    therapist = getattr(user, 'therapist_profile', None)
    if not user.is_authenticated:
        raise PermissionDenied
    if getattr(user, 'is_admin_user', False):
        return therapist
    if not therapist or not therapist.is_active:
        raise PermissionDenied('Professional Therapist Portal access required.')
    return therapist


def _unread_message_count(user, therapist):
    if not therapist or therapist.user_id != user.id:
        return 0
    return TherapistMessage.objects.filter(
        conversation__therapist=therapist,
        read_at__isnull=True,
    ).exclude(sender_id=user.id).count()


def _universal_context(request):
    therapist = getattr(request.user, 'therapist_profile', None)
    unread = Notification.objects.filter(user=request.user, is_read=False).count()
    unread_messages = _unread_message_count(request.user, therapist)
    path = request.path
    section = 'overview'
    for name in ('appointments', 'clients', 'messages', 'availability', 'notes', 'insights', 'resources', 'groups', 'referrals', 'reports', 'settings'):
        if f'/{name}/' in path or (name == 'notes' and '/pro/notes/' in path):
            section = name
            break
    if '/follow-ups/' in path:
        section = 'follow_ups'
    return {
        'therapist': therapist,
        'unread_notif_count': unread,
        'unread_message_count': unread_messages,
        'active_nav': section,
    }


@login_required
def overview(request):
    if getattr(request.user, 'must_change_password', False):
        return redirect('accounts:force_password_change')
    therapist = _professional_user(request)
    now = timezone.now()
    sessions = TherapySession.objects.filter(therapist=therapist).select_related('user')
    today = sessions.filter(session_date=now.date()).order_by('session_time')
    upcoming = sessions.filter(
        Q(status='scheduled') | Q(status='confirmed') | Q(status='rescheduled')
    ).order_by('session_date', 'session_time')[:10]
    pending = sessions.filter(status='pending')
    wallet = getattr(therapist, 'wallet', None)
    therapist_notifications = Notification.objects.filter(user=request.user).order_by('-created_at')[:12]
    return render(request, 'pro/overview.html', {
        **_universal_context(request),
        'today': today,
        'upcoming': upcoming,
        'pending': pending,
        'unread_messages': _unread_message_count(request.user, therapist),
        'wallet': wallet,
        'therapist_notifications': therapist_notifications,
    })


@login_required
def appointments(request):
    therapist = _professional_user(request)
    sessions = TherapySession.objects.filter(therapist=therapist).select_related('user').order_by('session_date', 'session_time')
    for session in sessions:
        session.room_state = session.room_access_state()
        session.has_room_link = (
            session.room_link_available and session.room_state != 'ended'
        )
    return render(request, 'pro/appointments.html', {**_universal_context(request), 'sessions': sessions})


@login_required
def clients(request):
    therapist = _professional_user(request)
    client_ids = therapist.sessions.values_list('user_id', flat=True).distinct()
    from django.contrib.auth import get_user_model
    clients = get_user_model().objects.filter(id__in=client_ids).order_by('full_name', 'username')
    query = request.GET.get('q', '').strip()
    if query:
        clients = clients.filter(Q(full_name__icontains=query) | Q(username__icontains=query) | Q(email__icontains=query))
    return render(request, 'pro/clients.html', {**_universal_context(request), 'clients': clients})


@login_required
def client_detail(request, client_id):
    therapist = _professional_user(request)
    if not therapist.sessions.filter(user_id=client_id).exists():
        raise PermissionDenied('No authorized client relationship exists.')
    client = get_object_or_404(__import__('django.contrib.auth', fromlist=['get_user_model']).get_user_model(), id=client_id)
    history = therapist.sessions.filter(user=client).prefetch_related(
        Prefetch(
            'session_notes',
            queryset=SessionNote.objects.filter(therapist=therapist).only(
                'id', 'session_id', 'draft', 'updated_at',
            ),
        ),
    ).order_by('-session_date', '-session_time')
    for session in history:
        session.room_state = session.room_access_state()
        session.has_room_link = session.room_link_available and session.room_state != 'ended'
    notes = SessionNote.objects.filter(
        therapist=therapist,
        client=client,
    ).select_related('session').order_by('-updated_at')
    follow_ups = FollowUp.objects.filter(
        therapist=therapist,
        client=client,
    ).select_related('session', 'source_note').order_by('is_completed', 'due_at')
    conversation_id = TherapistConversation.objects.filter(
        therapist=therapist,
        client=client,
    ).values_list('id', flat=True).first()
    return render(request, 'pro/client_detail.html', {
        **_universal_context(request),
        'client': client,
        'now': timezone.now(),
        'history': history,
        'notes': notes,
        'follow_ups': follow_ups,
        'conversation_id': conversation_id,
    })


@login_required
@require_http_methods(['GET', 'POST'])
def messages_view(request, conversation_id=None):
    therapist = getattr(request.user, 'therapist_profile', None)
    if (
        request.user.is_admin_user
        or request.user.role != 'therapist'
        or therapist is None
        or therapist.user_id != request.user.id
        or not therapist.is_verified
    ):
        raise PermissionDenied('Counsellor messaging requires your approved counsellor account.')

    conversation_query = TherapistConversation.objects.filter(
        therapist=therapist,
    ).select_related('client')
    if conversation_id is None:
        latest_messages = TherapistMessage.objects.filter(
            conversation_id=OuterRef('pk'),
        ).order_by('-created_at')
        conversations = conversation_query.annotate(
            latest_body=Subquery(latest_messages.values('body')[:1]),
            latest_created_at=Subquery(latest_messages.values('created_at')[:1]),
            latest_sender_id=Subquery(latest_messages.values('sender_id')[:1]),
            unread_count=Count(
                'messages',
                filter=Q(messages__read_at__isnull=True) & ~Q(messages__sender_id=request.user.id),
            ),
        ).order_by('-updated_at')[:100]
        return render(request, 'pro/messages.html', {
            **_universal_context(request),
            'conversations': conversations,
            'conversation': None,
            'thread_messages': [],
            'message_error': '',
        })

    conversation = get_object_or_404(
        conversation_query,
        id=conversation_id,
    )
    message_error = ''
    status_code = 200
    if request.method == 'POST':
        body = request.POST.get('message', '').strip()
        if not body:
            message_error = 'Write a message before sending.'
            status_code = 400
        elif len(body) > MESSAGE_MAX_LENGTH:
            message_error = f'Messages must be {MESSAGE_MAX_LENGTH} characters or fewer.'
            status_code = 400
        elif consume_message_rate_limit(request.user.id):
            message_error = 'You are sending messages too quickly. Please wait a moment.'
            status_code = 429
        else:
            try:
                create_conversation_message(conversation, request.user, body)
            except MessageRateLimitExceeded:
                message_error = 'You have reached the conversation message limit. Please wait a minute.'
                status_code = 429
            else:
                return redirect('professional_portal:messages_thread', conversation_id=conversation.id)

    if request.method == 'GET':
        mark_messages_read(conversation, request.user)
    return render(request, 'pro/messages.html', {
        **_universal_context(request),
        'conversations': conversation_query.order_by('-updated_at')[:100],
        'conversation': conversation,
        'thread_messages': serialize_messages(conversation, request.user),
        'message_error': message_error,
    }, status=status_code)


@login_required
def availability(request):
    therapist = _professional_user(request)
    availability, _ = ProfessionalAvailability.objects.get_or_create(therapist=therapist)
    weekdays = (
        ('Monday', 'monday'),
        ('Tuesday', 'tuesday'),
        ('Wednesday', 'wednesday'),
        ('Thursday', 'thursday'),
        ('Friday', 'friday'),
        ('Saturday', 'saturday'),
        ('Sunday', 'sunday'),
    )
    errors = []
    working_hours = availability.working_hours if isinstance(availability.working_hours, dict) else {}
    form_values = {}

    def parse_time(value, field_label):
        try:
            return datetime.strptime(value, '%H:%M').strftime('%H:%M')
        except ValueError:
            errors.append(f'Enter a valid {field_label} time.')
            return ''

    def parse_time_ranges(raw_value, field_label):
        ranges = []
        for line_number, line in enumerate(raw_value.splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            start_text, separator, end_text = line.partition('-')
            if not separator:
                errors.append(f'{field_label} line {line_number} must use start-end format, such as 12:00-13:00.')
                continue
            start = parse_time(start_text.strip(), f'{field_label} start')
            end = parse_time(end_text.strip(), f'{field_label} end')
            if start and end and start >= end:
                errors.append(f'{field_label} line {line_number} must end after it starts.')
            elif start and end:
                ranges.append({'start': start, 'end': end})
        return ranges

    if request.method == 'POST':
        submitted_hours = {}
        for day_name, day_key in weekdays:
            if request.POST.get(f'{day_key}_enabled') != 'on':
                continue
            start = parse_time(request.POST.get(f'{day_key}_start', ''), f'{day_name} start')
            end = parse_time(request.POST.get(f'{day_key}_end', ''), f'{day_name} end')
            if start and end and start >= end:
                errors.append(f'{day_name} must end after it starts.')
            elif start and end:
                submitted_hours[day_key] = {'start': start, 'end': end}

        breaks_text = request.POST.get('breaks', '')
        submitted_breaks = parse_time_ranges(breaks_text, 'Break')
        blocked_dates_text = request.POST.get('blocked_dates', '')
        submitted_blocked_dates = []
        for line_number, line in enumerate(blocked_dates_text.splitlines(), start=1):
            date_value = line.strip()
            if not date_value:
                continue
            try:
                parsed_date = datetime.strptime(date_value, '%Y-%m-%d').date()
            except ValueError:
                errors.append(f'Blocked date on line {line_number} must use YYYY-MM-DD format.')
                continue
            iso_date = parsed_date.isoformat()
            if iso_date not in submitted_blocked_dates:
                submitted_blocked_dates.append(iso_date)

        try:
            duration = int(request.POST.get('session_duration_minutes', '50'))
            daily_limit = int(request.POST.get('daily_limit', '8'))
            advance_window = int(request.POST.get('advance_window_days', '30'))
        except ValueError:
            errors.append('Session duration, daily limit, and booking window must be whole numbers.')
            duration, daily_limit, advance_window = 50, 8, 30
        if not 15 <= duration <= 180:
            errors.append('Session duration must be between 15 and 180 minutes.')
        if not 1 <= daily_limit <= 24:
            errors.append('Daily session limit must be between 1 and 24.')
        if not 1 <= advance_window <= 365:
            errors.append('Booking window must be between 1 and 365 days.')

        allows_virtual = request.POST.get('allows_virtual') == 'on'
        allows_physical = request.POST.get('allows_physical') == 'on'
        if not allows_virtual and not allows_physical:
            errors.append('Select at least one appointment type.')
        locations_text = request.POST.get('physical_locations', '')
        physical_locations = list(dict.fromkeys(
            line.strip() for line in locations_text.splitlines() if line.strip()
        ))

        form_values = {
            'days': [
                {
                    'name': day_name,
                    'key': day_key,
                    'enabled': request.POST.get(f'{day_key}_enabled') == 'on',
                    'start': request.POST.get(f'{day_key}_start', ''),
                    'end': request.POST.get(f'{day_key}_end', ''),
                }
                for day_name, day_key in weekdays
            ],
            'breaks': breaks_text,
            'blocked_dates': blocked_dates_text,
            'duration': request.POST.get('session_duration_minutes', '50'),
            'daily_limit': request.POST.get('daily_limit', '8'),
            'advance_window': request.POST.get('advance_window_days', '30'),
            'allows_virtual': allows_virtual,
            'allows_physical': allows_physical,
            'physical_locations': locations_text,
        }

        if not errors:
            availability.working_hours = submitted_hours
            availability.breaks = submitted_breaks
            availability.blocked_dates = submitted_blocked_dates
            availability.session_duration_minutes = duration
            availability.daily_limit = daily_limit
            availability.advance_window_days = advance_window
            availability.allows_virtual = allows_virtual
            availability.allows_physical = allows_physical
            availability.physical_locations = physical_locations
            availability.save()
            messages.success(request, 'Availability and schedule saved.')
            return redirect('professional_portal:availability')

    if not form_values:
        working_hours = {
            day_key: value
            for day_key, value in working_hours.items()
            if isinstance(value, dict)
        }
        form_values = {
            'days': [
                {
                    'name': day_name,
                    'key': day_key,
                    'enabled': bool(working_hours.get(day_key, {}).get('enabled', day_key in working_hours)),
                    'start': working_hours.get(day_key, {}).get('start', ''),
                    'end': working_hours.get(day_key, {}).get('end', ''),
                }
                for day_name, day_key in weekdays
            ],
            'breaks': '\n'.join(
                f"{item.get('start', '')}-{item.get('end', '')}"
                for item in availability.breaks
                if isinstance(item, dict)
            ) if isinstance(availability.breaks, list) else '',
            'blocked_dates': '\n'.join(
                item for item in availability.blocked_dates if isinstance(item, str)
            ) if isinstance(availability.blocked_dates, list) else '',
            'duration': availability.session_duration_minutes,
            'daily_limit': availability.daily_limit,
            'advance_window': availability.advance_window_days,
            'allows_virtual': availability.allows_virtual,
            'allows_physical': availability.allows_physical,
            'physical_locations': '\n'.join(
                item for item in availability.physical_locations if isinstance(item, str)
            ) if isinstance(availability.physical_locations, list) else '',
        }

    return render(request, 'pro/availability.html', {
        **_universal_context(request),
        'form_values': form_values,
        'availability_errors': errors,
    }, status=400 if errors else 200)


@login_required
def follow_ups(request):
    therapist = _professional_user(request)
    now = timezone.now()
    status_filter = request.GET.get('status', 'open').strip()
    valid_statuses = {'open', 'overdue', 'completed', 'all'}
    invalid_filter = status_filter not in valid_statuses
    if invalid_filter:
        status_filter = 'all'
    all_items = FollowUp.objects.filter(therapist=therapist)
    open_items = all_items.filter(is_completed=False)
    overdue_count = open_items.filter(due_at__lt=now).count()
    items = all_items
    if status_filter == 'open':
        items = open_items
    elif status_filter == 'overdue':
        items = open_items.filter(due_at__lt=now)
    elif status_filter == 'completed':
        items = all_items.filter(is_completed=True)
    items = items.select_related('client', 'session', 'source_note').order_by('is_completed', 'due_at')
    return render(request, 'pro/follow_ups.html', {
        **_universal_context(request),
        'follow_ups': items,
        'status_filter': status_filter,
        'invalid_filter': invalid_filter,
        'now': now,
        'open_count': open_items.count(),
        'overdue_count': overdue_count,
        'completed_count': all_items.filter(is_completed=True).count(),
    }, status=400 if invalid_filter else 200)


@login_required
@require_POST
def follow_up_complete(request, follow_up_id):
    therapist = _professional_user(request)
    with transaction.atomic():
        item = get_object_or_404(
            FollowUp.objects.select_for_update(),
            id=follow_up_id,
            therapist=therapist,
            is_completed=False,
        )
        item.is_completed = True
        item.completed_at = timezone.now()
        item.save(update_fields=['is_completed', 'completed_at'])
    messages.success(request, 'Follow-up marked complete.')
    return redirect('professional_portal:follow_ups')


@login_required
def earnings(request):
    therapist = _professional_user(request)
    wallet = getattr(therapist, 'wallet', None)
    transactions = WalletTransaction.objects.none()
    if wallet:
        transactions = WalletTransaction.objects.filter(wallet=wallet).select_related('session')[:50]
    return render(request, 'pro/earnings.html', {
        **_universal_context(request),
        'wallet': wallet,
        'transactions': transactions,
    })


@login_required
def session_notes(request):
    therapist = _session_note_therapist(request)
    all_notes = SessionNote.objects.filter(therapist=therapist).select_related('client', 'session')
    notes = all_notes
    query = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()
    client_id = request.GET.get('client', '').strip()
    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()

    if query:
        notes = notes.filter(
            Q(client__full_name__icontains=query)
            | Q(client__first_name__icontains=query)
            | Q(client__last_name__icontains=query)
            | Q(client__username__icontains=query)
            | Q(client__email__icontains=query)
        )
    if status == 'draft':
        notes = notes.filter(draft=True)
    elif status == 'finalized':
        notes = notes.filter(draft=False)
    if client_id.isdigit():
        notes = notes.filter(client_id=int(client_id))
    for parameter, lookup in (
        (date_from, 'session__session_date__gte'),
        (date_to, 'session__session_date__lte'),
    ):
        if parameter:
            try:
                notes = notes.filter(**{lookup: date.fromisoformat(parameter)})
            except ValueError:
                messages.error(request, 'Use YYYY-MM-DD for note date filters.')
                break

    noted_session_ids = SessionNote.objects.filter(
        therapist=therapist,
        session__isnull=False,
    ).values_list('session_id', flat=True)
    pending_sessions = TherapySession.objects.filter(
        therapist=therapist,
        status='completed',
    ).exclude(pk__in=noted_session_ids).select_related('user').order_by('-session_date')
    pending_count = pending_sessions.count()
    pending_sessions = pending_sessions[:25]
    return render(request, 'pro/session_notes.html', {
        **_universal_context(request),
        'notes': notes[:100],
        'query': query,
        'status_filter': status,
        'client_filter': client_id,
        'date_from': date_from,
        'date_to': date_to,
        'total_notes': all_notes.count(),
        'draft_count': all_notes.filter(draft=True).count(),
        'finalized_count': all_notes.filter(draft=False).count(),
        'pending_count': pending_count,
        'sessions_today': TherapySession.objects.filter(
            therapist=therapist,
            status='completed',
            session_date=timezone.localdate(),
        ).count(),
        'follow_up_count': FollowUp.objects.filter(
            therapist=therapist,
            is_completed=False,
        ).count(),
        'pending_sessions': pending_sessions,
    })


def _session_note_therapist(request):
    if request.user.is_admin_user:
        raise PermissionDenied('Session notes are available only to the assigned counsellor.')
    therapist = _professional_user(request)
    if therapist is None:
        raise PermissionDenied('Session notes are available only to the assigned counsellor.')
    return therapist


def _record_session_note_audit(note, request, action):
    SessionNoteAudit.objects.create(
        note=note,
        actor=request.user,
        action=action,
        ip_address=request.META.get('REMOTE_ADDR', '')[:45],
    )


def _dispatch_due_follow_up_reminders(user):
    therapist = getattr(user, 'therapist_profile', None)
    if not therapist or not therapist.is_active or therapist.user_id != user.id:
        return 0
    now = timezone.now()
    with transaction.atomic():
        due_items = list(FollowUp.objects.select_for_update().filter(
            therapist=therapist,
            is_completed=False,
            due_at__lte=now,
            reminder_sent_at__isnull=True,
        ))
        for item in due_items:
            Notification.objects.create(
                user=user,
                title='Counsellor follow-up due',
                message='A scheduled client follow-up is due. Open Follow-ups to review the action plan.',
                link=reverse('professional_portal:follow_ups'),
            )
            item.reminder_sent_at = now
            item.save(update_fields=['reminder_sent_at'])
    return len(due_items)


def _session_note_payload_from_form(form_data):
    errors = []
    template = form_data.get('template', 'individual')
    delivery_mode = form_data.get('delivery_mode', 'online')
    if template not in dict(SessionNote.TEMPLATE_CHOICES):
        errors.append('Choose a valid note template.')
    if delivery_mode not in dict(SessionNote.DELIVERY_MODE_CHOICES):
        errors.append('Choose online or in-person delivery.')

    payload = {}
    for field, label in SESSION_NOTE_FIELDS:
        value = form_data.get(field, '').strip()
        if len(value) > 10000:
            errors.append(f'{label} must be 10,000 characters or fewer.')
        payload[field] = value

    follow_up_date = form_data.get('follow_up_date', '').strip()
    if follow_up_date:
        try:
            date.fromisoformat(follow_up_date)
        except ValueError:
            errors.append('Enter a valid follow-up date.')
    if follow_up_date and not payload['action_plan']:
        errors.append('Add an action plan before scheduling a follow-up.')
    payload['follow_up_date'] = follow_up_date
    payload['template'] = template
    payload['delivery_mode'] = delivery_mode
    return template, delivery_mode, payload, errors


def _decode_session_note_content(encrypted_content):
    if not encrypted_content:
        return {}
    plain_text = decrypt_note(encrypted_content)
    try:
        payload = json.loads(plain_text)
    except json.JSONDecodeError:
        return {'discussion_summary': plain_text}
    return payload if isinstance(payload, dict) else {'discussion_summary': plain_text}


def _session_note_form_context(request, session, note_data, errors=None, note=None):
    note_data = {
        **note_data,
        'template': note_data.get('template', note.template if note else 'individual'),
        'delivery_mode': note_data.get('delivery_mode', note.delivery_mode if note else 'online'),
    }
    return {
        **_universal_context(request),
        'session': session,
        'note': note,
        'note_data': note_data,
        'note_sections': [
            {'field': field, 'label': label, 'value': note_data.get(field, '')}
            for field, label in SESSION_NOTE_FIELDS
        ],
        'template_choices': SessionNote.TEMPLATE_CHOICES,
        'delivery_choices': SessionNote.DELIVERY_MODE_CHOICES,
        'form_errors': errors or [],
    }


def _create_note_follow_up(note, note_data):
    follow_up_date = note_data.get('follow_up_date')
    if not follow_up_date:
        return
    due_day = date.fromisoformat(follow_up_date)
    due_at = timezone.make_aware(
        datetime.combine(due_day, time(9, 0)),
        timezone.get_current_timezone(),
    )
    FollowUp.objects.get_or_create(
        source_note=note,
        defaults={
            'therapist': note.therapist,
            'client': note.client,
            'session': note.session,
            'due_at': due_at,
            'outcome': 'Follow-up scheduled; see the linked session note.',
        },
    )


@login_required
@require_http_methods(['GET', 'POST'])
def session_note_create(request, session_id):
    therapist = _session_note_therapist(request)
    session = get_object_or_404(
        TherapySession.objects.select_related('user'),
        id=session_id,
        therapist=therapist,
        status='completed',
    )
    existing_note = SessionNote.objects.filter(session=session).first()
    if existing_note:
        if existing_note.therapist_id != therapist.id:
            raise PermissionDenied('This session note is not assigned to you.')
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({
                'status': 'existing',
                'url': reverse('professional_portal:session_note_detail', args=[existing_note.id]),
            })
        return redirect('professional_portal:session_note_detail', note_id=existing_note.id)

    note_data = {field: '' for field in SESSION_NOTE_FIELD_KEYS}
    note_data.update({'template': 'individual', 'delivery_mode': 'online', 'follow_up_date': ''})
    errors = []
    if request.method == 'POST':
        template, delivery_mode, note_data, errors = _session_note_payload_from_form(request.POST)
        action = request.POST.get('action', 'save_draft')
        if action not in ('save_draft', 'finalize'):
            errors.append('Choose save draft or finalize.')
        if action == 'finalize' and not any(note_data[field] for field in SESSION_NOTE_FIELD_KEYS):
            errors.append('Add at least one note section before finalizing.')
        if not errors:
            with transaction.atomic():
                locked_session = get_object_or_404(
                    TherapySession.objects.select_for_update(),
                    id=session.id,
                    therapist=therapist,
                    status='completed',
                )
                existing_note = SessionNote.objects.select_for_update().filter(
                    session=locked_session,
                ).first()
                if existing_note:
                    if existing_note.therapist_id != therapist.id:
                        raise PermissionDenied('This session note is not assigned to you.')
                    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                        return JsonResponse({
                            'status': 'existing',
                            'url': reverse('professional_portal:session_note_detail', args=[existing_note.id]),
                        })
                    return redirect('professional_portal:session_note_detail', note_id=existing_note.id)
                is_final = action == 'finalize'
                note = SessionNote.objects.create(
                    therapist=therapist,
                    client=locked_session.user,
                    session=locked_session,
                    encrypted_content=encrypt_note(json.dumps(note_data, ensure_ascii=False)),
                    template=template,
                    delivery_mode=delivery_mode,
                    draft=not is_final,
                    finalized_at=timezone.now() if is_final else None,
                )
                _record_session_note_audit(note, request, 'create')
                if is_final:
                    _record_session_note_audit(note, request, 'finalize')
                    _create_note_follow_up(note, note_data)
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({
                    'status': 'created',
                    'url': reverse('professional_portal:session_note_detail', args=[note.id]),
                })
            messages.success(request, 'Session note finalized.' if action == 'finalize' else 'Draft saved.')
            return redirect('professional_portal:session_note_detail', note_id=note.id)
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'errors': errors}, status=400)

    return render(
        request,
        'pro/session_note_form.html',
        _session_note_form_context(request, session, note_data, errors),
        status=400 if errors else 200,
    )


@login_required
@require_http_methods(['GET', 'POST'])
def session_note_detail(request, note_id):
    therapist = _session_note_therapist(request)
    note = get_object_or_404(
        SessionNote.objects.select_related('client', 'session', 'therapist'),
        id=note_id,
        therapist=therapist,
    )
    if note.session_id and note.session.therapist_id != therapist.id:
        raise PermissionDenied('This note is not linked to your assigned session.')

    if request.method == 'POST':
        if not note.draft:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({'error': 'Finalized notes cannot be edited.'}, status=409)
            messages.error(request, 'Finalized notes are locked. Add a dated addendum instead.')
            return redirect('professional_portal:session_note_detail', note_id=note.id)
        action = request.POST.get('action', 'save_draft')
        template, delivery_mode, note_data, errors = _session_note_payload_from_form(request.POST)
        if action not in ('save_draft', 'finalize'):
            errors.append('Choose save draft or finalize.')
        if action == 'finalize' and not any(note_data[field] for field in SESSION_NOTE_FIELD_KEYS):
            errors.append('Add at least one note section before finalizing.')
        if errors:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({'errors': errors}, status=400)
            return render(
                request,
                'pro/session_note_form.html',
                _session_note_form_context(request, note.session, note_data, errors, note),
                status=400,
            )

        with transaction.atomic():
            note = get_object_or_404(
                SessionNote.objects.select_for_update(),
                id=note_id,
                therapist=therapist,
                draft=True,
            )
            try:
                previous_payload = _decode_session_note_content(note.encrypted_content)
            except InvalidToken:
                logger.exception('Could not decrypt session note %s during draft update.', note.id)
                if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                    return JsonResponse({'error': 'This note cannot be decrypted.'}, status=500)
                messages.error(request, 'This note cannot be decrypted. Contact support before changing encryption settings.')
                return redirect('professional_portal:session_notes')
            changed = (
                previous_payload != note_data
                or note.template != template
                or note.delivery_mode != delivery_mode
            )
            note.template = template
            note.delivery_mode = delivery_mode
            if changed:
                note.encrypted_content = encrypt_note(json.dumps(note_data, ensure_ascii=False))
            if action == 'finalize':
                note.draft = False
                note.finalized_at = timezone.now()
                note.save()
                _record_session_note_audit(note, request, 'finalize')
                _create_note_follow_up(note, note_data)
            elif changed:
                note.save()
                _record_session_note_audit(note, request, 'update')

        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({
                'status': 'ok',
                'updated_at': timezone.localtime(note.updated_at).isoformat(),
            })
        messages.success(request, 'Session note finalized.' if action == 'finalize' else 'Draft saved.')
        return redirect('professional_portal:session_note_detail', note_id=note.id)

    _record_session_note_audit(note, request, 'read')
    try:
        note_data = _decode_session_note_content(note.encrypted_content)
        addenda = [
            {
                'content': decrypt_note(addendum.encrypted_content),
                'created_at': addendum.created_at,
                'created_by': addendum.created_by,
            }
            for addendum in note.addenda.select_related('created_by').all()
        ]
    except InvalidToken:
        logger.exception('Could not decrypt session note %s for its assigned counsellor.', note.id)
        messages.error(request, 'This note cannot be decrypted. Contact support before changing encryption settings.')
        return redirect('professional_portal:session_notes')

    session = note.session
    return render(request, 'pro/session_note_form.html', {
        **_session_note_form_context(request, session, note_data, note=note),
        'addenda': addenda,
        'audit_rows': note.audit_rows.select_related('actor')[:20],
    })


@login_required
@require_POST
def session_note_addendum(request, note_id):
    therapist = _session_note_therapist(request)
    content = request.POST.get('content', '').strip()
    if not content or len(content) > 10000:
        messages.error(request, 'Addendum text is required and must be 10,000 characters or fewer.')
        return redirect('professional_portal:session_note_detail', note_id=note_id)
    with transaction.atomic():
        note = get_object_or_404(
            SessionNote.objects.select_for_update(),
            id=note_id,
            therapist=therapist,
            draft=False,
        )
        SessionNoteAddendum.objects.create(
            note=note,
            created_by=request.user,
            encrypted_content=encrypt_note(content),
        )
        _record_session_note_audit(note, request, 'addendum')
    messages.success(request, 'Dated addendum added. The finalized note was not changed.')
    return redirect('professional_portal:session_note_detail', note_id=note_id)


@login_required
@require_POST
def session_note_export(request, note_id):
    therapist = _session_note_therapist(request)
    note = get_object_or_404(
        SessionNote.objects.only('id', 'therapist_id', 'draft'),
        id=note_id,
        therapist=therapist,
        draft=False,
    )
    _record_session_note_audit(note, request, 'export')
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'status': 'ok'})
    return redirect('professional_portal:session_note_detail', note_id=note.id)


@login_required
def insights(request):
    therapist = _professional_user(request)
    if therapist is None:
        raise PermissionDenied('Insights are available to an assigned counsellor.')
    today = timezone.localdate()
    sessions = TherapySession.objects.filter(therapist=therapist)
    start_month = today.replace(day=1)
    month_index = start_month.year * 12 + start_month.month - 1 - 5
    first_month = date(month_index // 12, month_index % 12 + 1, 1)
    trend_rows = sessions.filter(
        session_date__gte=first_month,
        session_date__lte=today,
    ).values('session_date', 'status').annotate(total=Count('id'))
    monthly_totals = {}
    for row in trend_rows:
        month = row['session_date'].replace(day=1)
        bucket = monthly_totals.setdefault(month, {'total': 0, 'completed': 0})
        bucket['total'] += row['total']
        if row['status'] == 'completed':
            bucket['completed'] += row['total']
    trend = []
    for offset in range(6):
        month_index = first_month.year * 12 + first_month.month - 1 + offset
        month = date(month_index // 12, month_index % 12 + 1, 1)
        values = monthly_totals.get(month, {'total': 0, 'completed': 0})
        trend.append({
            'label': month.strftime('%b %Y'),
            'total': values['total'],
            'completed': values['completed'],
        })
    max_monthly_sessions = max((item['total'] for item in trend), default=0)
    for item in trend:
        item['bar_width'] = round(item['total'] * 100 / max_monthly_sessions) if max_monthly_sessions else 0

    return render(request, 'pro/insights.html', {
        **_universal_context(request),
        'client_count': sessions.values('user_id').distinct().count(),
        'upcoming_count': sessions.filter(
            status__in=('scheduled', 'confirmed', 'rescheduled'),
            session_date__gte=today,
        ).count(),
        'completed_count': sessions.filter(status='completed').count(),
        'open_follow_up_count': FollowUp.objects.filter(
            therapist=therapist,
            is_completed=False,
        ).count(),
        'overdue_follow_up_count': FollowUp.objects.filter(
            therapist=therapist,
            is_completed=False,
            due_at__lt=timezone.now(),
        ).count(),
        'trend': trend,
    })


@login_required
def resources(request):
    _professional_user(request)
    resources = TherapyResource.objects.filter(is_active=True)
    query = request.GET.get('q', '').strip()
    category = request.GET.get('category', '').strip()
    if query:
        resources = resources.filter(
            Q(title__icontains=query)
            | Q(description__icontains=query)
            | Q(category__icontains=query)
            | Q(resource_type__icontains=query)
        )
    if category:
        resources = resources.filter(category=category)
    resources = resources.order_by('category', 'title')
    for resource in resources:
        parsed_url = urlsplit(resource.url)
        resource.safe_url = (
            resource.url
            if parsed_url.scheme in ('http', 'https') and parsed_url.netloc
            else ''
        )
    categories = TherapyResource.objects.filter(
        is_active=True,
    ).order_by('category').values_list('category', flat=True).distinct()
    return render(request, 'pro/resources.html', {
        **_universal_context(request),
        'resources': resources,
        'categories': categories,
        'query': query,
        'selected_category': category,
    })


def _notify_group_session_published(session):
    user_model = get_user_model()
    detail_link = reverse('community:group_counselling_detail', args=[session.id])
    link = (
        reverse('community:group_counselling_room', args=[session.id])
        if session.session_format == 'virtual'
        else detail_link
    )
    facilitator_link = (
        reverse('community:group_counselling_room', args=[session.id])
        if session.session_format == 'virtual'
        else reverse('professional_portal:groups')
    )
    starts_label = timezone.localtime(session.starts_at).strftime('%b %d, %Y at %I:%M %p')
    message = (
        f'A new group counselling session is available: {session.title}. '
        f'It starts {starts_label}. Registration closes '
        f'{timezone.localtime(session.registration_closes_at).strftime("%b %d, %Y at %I:%M %p")}. '
        + (
            'Open this link to review the session and register. Room entry is limited to registered participants.'
            if session.session_format == 'virtual'
            else 'Open this link to review the session and register.'
        )
    )
    recipients = user_model.objects.filter(is_active=True)
    if session.facilitator.user_id:
        recipients = recipients.exclude(pk=session.facilitator.user_id)
    recipient_ids = recipients.values_list('pk', flat=True).iterator(chunk_size=500)
    while True:
        batch = list(islice(recipient_ids, 500))
        if not batch:
            break
        Notification.objects.bulk_create(
            [
                Notification(
                    user_id=user_id,
                    type='community',
                    title=f'New group session: {session.title}',
                    message=message,
                    link=link,
                    icon='people',
                )
                for user_id in batch
            ],
            batch_size=500,
        )
    if session.facilitator.user_id:
        Notification.objects.create(
            user_id=session.facilitator.user_id,
            type='community',
            title=f'Your group session is published: {session.title}',
            message='The session is now visible to the community. Use this link to manage the live room.',
            link=facilitator_link,
            icon='people',
        )


@login_required
def groups(request):
    therapist = _professional_user(request)
    is_admin = request.user.is_admin_user
    if not is_admin and (not therapist or not therapist.is_verified):
        raise PermissionDenied('Only verified professionals can manage group counselling sessions.')

    if request.method == 'POST':
        action = request.POST.get('action', 'create')
        if action == 'create':
            if is_admin:
                facilitator = get_object_or_404(
                    Therapist,
                    id=request.POST.get('facilitator_id'),
                    is_active=True,
                    is_verified=True,
                )
            else:
                facilitator = therapist

            title = request.POST.get('title', '').strip()
            description = request.POST.get('description', '').strip()
            category = request.POST.get('category', '')
            session_format = request.POST.get('session_format', '')
            venue = request.POST.get('venue', '').strip()
            meeting_url = request.POST.get('virtual_meeting_url', '').strip()
            resources = request.POST.get('resources', '').strip()
            registration_deadline_raw = request.POST.get('registration_deadline', '').strip()
            try:
                starts_at = timezone.make_aware(
                    datetime.strptime(request.POST.get('starts_at', ''), '%Y-%m-%dT%H:%M'),
                    timezone.get_current_timezone(),
                )
                registration_deadline = (
                    timezone.make_aware(
                        datetime.strptime(registration_deadline_raw, '%Y-%m-%dT%H:%M'),
                        timezone.get_current_timezone(),
                    )
                    if registration_deadline_raw
                    else None
                )
                duration = int(request.POST.get('duration_minutes', '60'))
                capacity = int(request.POST.get('capacity', '12'))
            except (TypeError, ValueError):
                messages.error(request, 'Enter valid session and registration times, duration, and participant capacity.')
                return redirect('professional_portal:groups')

            errors = []
            if not title or len(title) > 200:
                errors.append('Enter a session title of 1-200 characters.')
            if not description:
                errors.append('Provide a description and session expectations.')
            if category not in dict(GroupCounsellingSession.CATEGORY_CHOICES):
                errors.append('Choose a valid group category.')
            if starts_at <= timezone.now():
                errors.append('Group sessions must be scheduled for a future date and time.')
            if registration_deadline and registration_deadline <= timezone.now():
                errors.append('Registration must close at a future date and time.')
            if registration_deadline and registration_deadline > starts_at:
                errors.append('Registration must close before the session starts.')
            if not 15 <= duration <= 180:
                errors.append('Duration must be between 15 and 180 minutes.')
            if not 2 <= capacity <= 100:
                errors.append('Capacity must be between 2 and 100 participants.')
            if session_format not in dict(GroupCounsellingSession.FORMAT_CHOICES):
                errors.append('Choose virtual or in-person delivery.')
            if session_format == 'virtual' and meeting_url:
                try:
                    URLValidator(schemes=['https'])(meeting_url)
                except ValidationError:
                    errors.append('Enter a valid HTTPS fallback meeting URL.')
            if session_format == 'physical' and not venue:
                errors.append('Provide a venue for in-person sessions.')
            resource_links = [line.strip() for line in resources.splitlines() if line.strip()]
            for link in resource_links:
                try:
                    URLValidator(schemes=['https'])(link)
                except ValidationError:
                    errors.append('Session resources must be valid HTTPS URLs, one per line.')
                    break
            if errors:
                for error in errors:
                    messages.error(request, error)
                return redirect('professional_portal:groups')

            try:
                with transaction.atomic():
                    session = GroupCounsellingSession.objects.create(
                        title=title,
                        description=description,
                        category=category,
                        facilitator=facilitator,
                        created_by=request.user,
                        starts_at=starts_at,
                        registration_deadline=registration_deadline,
                        duration_minutes=duration,
                        capacity=capacity,
                        session_format=session_format,
                        venue=venue,
                        virtual_meeting_url=meeting_url if session_format == 'virtual' else '',
                        resources=resources,
                    )
                    _notify_group_session_published(session)
            except DatabaseError:
                logger.exception('Could not publish group counselling session for facilitator %s', facilitator.pk)
                messages.error(
                    request,
                    'The session could not be published because the session or its '
                    'notifications could not be saved. Please try again.',
                )
                return redirect('professional_portal:groups')
            messages.success(request, 'Group counselling session published.')
            return redirect('professional_portal:groups')

        session = get_object_or_404(GroupCounsellingSession, id=request.POST.get('session_id'))
        if not is_admin and session.facilitator_id != therapist.id:
            raise PermissionDenied('You can only manage your own group sessions.')
        if action == 'cancel_session':
            if session.status != 'scheduled':
                messages.error(request, 'Only scheduled group sessions can be cancelled.')
                return redirect('professional_portal:groups')
            if (
                livekit_is_configured()
                and session.session_format == 'virtual'
                and session.starts_at - timezone.timedelta(minutes=15) <= timezone.now()
            ):
                messages.error(request, 'A virtual group session cannot be cancelled after its live room opens.')
                return redirect('professional_portal:groups')
            session.status = 'cancelled'
            session.save(update_fields=['status', 'updated_at'])
            for registration in session.registrations.filter(status='registered').select_related('participant'):
                Notification.objects.create(
                    user=registration.participant,
                    type='community',
                    title=f'Group session cancelled: {session.title}',
                    message='Your facilitator cancelled this group counselling session.',
                    link=f'/group-counselling/{session.id}/',
                    icon='calendar-x',
                )
            messages.success(request, 'Group session cancelled and registered participants notified.')
            return redirect('professional_portal:groups')
        if action == 'reschedule':
            try:
                new_start = timezone.make_aware(
                    datetime.strptime(request.POST.get('starts_at', ''), '%Y-%m-%dT%H:%M'),
                    timezone.get_current_timezone(),
                )
            except (TypeError, ValueError):
                messages.error(request, 'Enter a valid replacement session date and time.')
                return redirect('professional_portal:groups')
            if session.status != 'scheduled' or new_start <= timezone.now():
                messages.error(request, 'Choose a future date for a scheduled session.')
                return redirect('professional_portal:groups')
            if session.registrations.filter(status='attended').exists():
                messages.error(request, 'A session with recorded attendance cannot be rescheduled.')
                return redirect('professional_portal:groups')
            now = timezone.now()
            session.starts_at = new_start
            session.reminder_sent_at = None
            session.start_reminder_sent_at = None
            session.room_started_at = None
            if session.registration_deadline and (
                session.registration_deadline <= now
                or session.registration_deadline >= new_start
            ):
                session.registration_deadline = new_start
            session.save(update_fields=[
                'starts_at',
                'reminder_sent_at',
                'start_reminder_sent_at',
                'room_started_at',
                'registration_deadline',
                'updated_at',
            ])
            session.registrations.filter(status='registered').update(
                start_reminder_sent_at=None,
                room_joined_at=None,
            )
            notification_link = (
                reverse('community:group_counselling_room', args=[session.id])
                if session.session_format == 'virtual'
                else reverse('community:group_counselling_detail', args=[session.id])
            )
            for registration in session.registrations.filter(status='registered').select_related('participant'):
                Notification.objects.create(
                    user=registration.participant,
                    type='community',
                    title=f'Group session rescheduled: {session.title}',
                    message=f'Your group session has a new start time: {timezone.localtime(new_start).strftime("%b %d, %Y at %I:%M %p")}.',
                    link=notification_link,
                    icon='calendar-event',
                )
            messages.success(request, 'Session time updated and participants notified.')
            return redirect('professional_portal:groups')
        if action == 'complete_session':
            if session.starts_at > timezone.now():
                messages.error(request, 'A future group session cannot be marked complete.')
            elif session.status == 'scheduled':
                session.status = 'completed'
                session.save(update_fields=['status', 'updated_at'])
                messages.success(request, 'Group session marked complete.')
            return redirect('professional_portal:groups')
        if action == 'attendance':
            if session.status != 'completed':
                messages.error(request, 'Mark the session complete before recording attendance.')
                return redirect('professional_portal:groups')
            registration = get_object_or_404(
                GroupCounsellingRegistration,
                id=request.POST.get('registration_id'),
                session=session,
            )
            status = request.POST.get('status', '')
            if status not in ('attended', 'absent'):
                messages.error(request, 'Choose attended or absent.')
            else:
                registration.status = status
                registration.save(update_fields=['status', 'updated_at'])
                messages.success(request, 'Attendance updated.')
            return redirect('professional_portal:groups')
        messages.error(request, 'Unknown group management action.')
        return redirect('professional_portal:groups')

    sessions = GroupCounsellingSession.objects.all() if is_admin else GroupCounsellingSession.objects.filter(facilitator=therapist)
    sessions = list(sessions.select_related('facilitator').prefetch_related(
        'registrations__participant',
    ).order_by('-starts_at'))
    now = timezone.now()
    livekit_configured = livekit_is_configured()
    for session in sessions:
        room_opens_at = session.starts_at - timezone.timedelta(minutes=15)
        room_closes_at = session.starts_at + timezone.timedelta(minutes=session.duration_minutes)
        session.registration_open = session.registration_is_open(now)
        session.can_reschedule = (
            session.status == 'scheduled'
            and not any(registration.status == 'attended' for registration in session.registrations.all())
        )
        session.live_room_open = (
            livekit_configured
            and session.session_format == 'virtual'
            and session.status == 'scheduled'
            and room_opens_at <= now < room_closes_at
        )
    return render(request, 'pro/groups.html', {
        **_universal_context(request),
        'title': 'Group Counselling',
        'sessions': sessions,
        'categories': GroupCounsellingSession.CATEGORY_CHOICES,
        'facilitators': Therapist.objects.filter(is_active=True, is_verified=True).order_by('name') if is_admin else [],
        'is_group_admin': is_admin,
        'now': now,
        'livekit_configured': livekit_configured,
    })


@login_required
def referrals(request):
    therapist = _professional_user(request)
    referral_directory = Therapist.objects.filter(
        is_active=True,
        is_verified=True,
    ).exclude(id=getattr(therapist, 'id', None)).order_by(
        'professional_type', 'name',
    )[:50]
    return render(request, 'pro/referrals.html', {
        **_universal_context(request),
        'referral_directory': referral_directory,
        'directory_url': reverse('therapists:therapists'),
        'clients_url': reverse('professional_portal:clients'),
    })


@login_required
def reports(request):
    therapist = _professional_user(request)
    if therapist is None:
        raise PermissionDenied('Reports are available to an assigned counsellor.')
    today = timezone.localdate()
    month_start = today.replace(day=1)
    month_sessions = TherapySession.objects.filter(
        therapist=therapist,
        session_date__gte=month_start,
        session_date__lte=today,
    )
    status_totals = dict(
        month_sessions.values_list('status')
        .annotate(total=Count('id'))
        .values_list('status', 'total')
    )
    status_rows = [
        {'label': label, 'total': status_totals.get(value, 0)}
        for value, label in TherapySession.STATUS_CHOICES
    ]
    return render(request, 'pro/reports.html', {
        **_universal_context(request),
        'report_month': today.strftime('%B %Y'),
        'session_count': month_sessions.count(),
        'completed_count': month_sessions.filter(status='completed').count(),
        'client_count': month_sessions.values('user_id').distinct().count(),
        'notes_count': SessionNote.objects.filter(
            therapist=therapist,
            created_at__date__gte=month_start,
            created_at__date__lte=today,
        ).count(),
        'follow_ups_due': FollowUp.objects.filter(
            therapist=therapist,
            is_completed=False,
            due_at__date__gte=month_start,
            due_at__date__lte=today,
        ).count(),
        'status_rows': status_rows,
        'report_sessions': month_sessions.select_related('user').prefetch_related(
            Prefetch(
                'session_notes',
                queryset=SessionNote.objects.filter(therapist=therapist).only(
                    'id', 'session_id',
                ),
            ),
        ).order_by('-session_date', '-session_time')[:50],
    })


@login_required
def settings_view(request):
    _professional_user(request)
    from apps.accounts.views import settings_view as account_settings_view

    return account_settings_view(request, portal=True)


@login_required
def profile_settings(request):
    _professional_user(request)
    from apps.accounts.views import profile_view as account_profile_view

    return account_profile_view(request, portal=True)


@login_required
def portal_notifications(request):
    _professional_user(request)
    if request.method != 'GET':
        return JsonResponse({'status': 'method_not_allowed'}, status=405)
    dispatch_group_session_reminders()
    dispatch_group_session_start_reminders(request.user)
    _dispatch_due_follow_up_reminders(request.user)
    notifications = list(Notification.objects.filter(
        user=request.user,
        is_read=False,
    ).order_by('-created_at'))
    allowed_hosts = {request.get_host()}
    for notification in notifications:
        notification.portal_link = (
            notification.link
            if notification.link
            and url_has_allowed_host_and_scheme(
                notification.link,
                allowed_hosts=allowed_hosts,
                require_https=request.is_secure(),
            )
            else ''
        )
    return render(request, 'pro/notifications.html', {
        **_universal_context(request),
        'notifications': notifications,
    })


@login_required
def portal_notifications_feed(request):
    therapist = _professional_user(request)
    if request.method != 'GET':
        return JsonResponse({'status': 'method_not_allowed'}, status=405)
    dispatch_group_session_reminders()
    due_reminders = dispatch_group_session_start_reminders(request.user)
    _dispatch_due_follow_up_reminders(request.user)
    notifications = Notification.objects.filter(
        user=request.user,
        is_read=False,
    ).order_by('-created_at')[:30]
    return JsonResponse({
        'notifications': [
            {
                'id': notification.id,
                'title': notification.title,
                'message': notification.message,
                'created_at': notification.created_at.isoformat(),
                'link': notification.link or '',
            }
            for notification in notifications
        ],
        'unread_count': Notification.objects.filter(user=request.user, is_read=False).count(),
        'unread_message_count': _unread_message_count(request.user, therapist),
        'due_reminders': due_reminders,
    })


@login_required
@require_POST
def portal_notification_read(request, notification_id):
    _professional_user(request)
    notification = get_object_or_404(
        Notification,
        id=notification_id,
        user=request.user,
    )
    if not notification.is_read:
        notification.is_read = True
        notification.read_at = timezone.now()
        notification.save(update_fields=['is_read', 'read_at'])
    remaining = Notification.objects.filter(user=request.user, is_read=False).count()
    if request.headers.get('x-requested-with') != 'XMLHttpRequest':
        return redirect('professional_portal:notifications')
    return JsonResponse({'status': 'ok', 'unread_count': remaining})


@login_required
@require_POST
def portal_notifications_read_all(request):
    _professional_user(request)
    Notification.objects.filter(
        user=request.user,
        is_read=False,
    ).update(is_read=True, read_at=timezone.now())
    if request.headers.get('x-requested-with') != 'XMLHttpRequest':
        return redirect('professional_portal:notifications')
    return JsonResponse({'status': 'ok', 'unread_count': 0})


def _room_session(request, room_code):
    session = get_object_or_404(
        TherapySession.objects.select_related('user', 'therapist', 'therapist__user'),
        room_code=room_code,
    )
    is_counselor = session.therapist.user_id == request.user.id
    is_client = session.user_id == request.user.id
    if not (is_counselor or is_client):
        raise PermissionDenied('Only the assigned counselor and booked client can enter.')
    if not session.room_link_available:
        raise PermissionDenied('This appointment has ended or was cancelled.')
    now = timezone.now()
    room_state = session.room_access_state(now=now)
    if room_state == 'ended':
        raise PermissionDenied('The consultation room is only available during the appointment window.')
    return session, is_counselor, room_state


@login_required
def session_room_entry(request, room_code, expected_role):
    if expected_role not in ('counselor', 'client'):
        raise PermissionDenied('Invalid session room entry.')
    _, is_counselor, _ = _room_session(request, room_code)
    if (expected_role == 'counselor') != is_counselor:
        raise PermissionDenied('Use the session room link provided for your role.')
    return redirect('professional_portal:session_room', room_code=room_code)


@login_required
def session_room(request, room_code):
    session, is_counselor, room_state = _room_session(request, room_code)
    from apps.therapists.models import TherapyRoomSignal

    role = 'counselor' if is_counselor else 'client'
    peer_name = session.user.display_title if is_counselor else session.therapist.name
    self_name = session.therapist.name if is_counselor else session.user.display_title
    return render(request, 'pro/session_room.html', {
        'room_id': room_code,
        'session': session,
        'room_state': room_state,
        'signal_cursor': (
            TherapyRoomSignal.objects.filter(session=session)
            .order_by('-id')
            .values_list('id', flat=True)
            .first()
            or 0
        ),
        'seconds_until_start': max(0, int((session.scheduled_start_dt - timezone.now()).total_seconds())),
        'role': role,
        'self_name': self_name,
        'peer_name': peer_name,
        'appointment_end_iso': session.scheduled_end_dt.isoformat(),
        'signaling_url': '/pro/room/' + room_code + '/signal/',
        'leave_url': (
            reverse('professional_portal:appointments')
            if is_counselor
            else reverse('therapists:my_appointments')
        ),
        'ice_servers_json': json.dumps([{'urls': 'stun:stun.l.google.com:19302'}]),
    })


@login_required
def session_room_signal(request, room_code):
    session, is_counselor, room_state = _room_session(request, room_code)
    if request.method == 'GET':
        since = request.GET.get('since', '0')
        try:
            since_id = int(since)
        except (TypeError, ValueError):
            since_id = 0
        from apps.therapists.models import TherapyRoomSignal
        events = (
            TherapyRoomSignal.objects.none()
            if room_state == 'upcoming'
            else TherapyRoomSignal.objects.filter(
                session=session,
                id__gt=since_id,
            ).select_related('sender').order_by('id')[:80]
        )
        return JsonResponse({
            'events': [
                {
                    'id': event.id,
                    'type': event.signal_type,
                    'payload': json.loads(event.payload) if event.payload else {},
                    'from_role': 'counselor' if event.sender_id == session.therapist.user_id else 'client',
                    'sender_id': event.sender_id,
                }
                for event in events
            ],
            'signals': [
                {
                    'id': event.id,
                    'sender_id': event.sender_id,
                    'sender_name': event.sender.display_title,
                    'is_self': event.sender_id == request.user.id,
                    'signal_type': event.signal_type,
                    'payload': event.payload,
                }
                for event in events
            ],
            'cursor': events[len(events) - 1].id if events else since_id,
            'room_state': room_state,
        })
    if request.method != 'POST':
        return JsonResponse({'status': 'method_not_allowed'}, status=405)
    if room_state != 'live':
        return JsonResponse({'status': 'closed', 'room_state': room_state}, status=403)
    try:
        body = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'status': 'invalid'}, status=400)
    signal_type = body.get('type', '')
    if signal_type not in ('join', 'admit', 'offer', 'answer', 'ice', 'chat', 'share_state', 'end'):
        return JsonResponse({'status': 'invalid_signal'}, status=400)
    if signal_type == 'admit':
        if not is_counselor:
            return JsonResponse({'status': 'forbidden'}, status=403)
        session.admitted_at = timezone.now()
        session.status = 'in_progress'
        session.save(update_fields=['admitted_at', 'status'])
    if signal_type == 'end':
        if not is_counselor:
            return JsonResponse({'status': 'forbidden'}, status=403)
        now = timezone.now()
        session.status = 'completed'
        session.room_ended_at = now
        session.attendance_status = 'present' if session.admitted_at else 'partial'
        elapsed = int((now - session.admitted_at).total_seconds() / 60) if session.admitted_at else 0
        session.actual_duration_minutes = max(0, elapsed)
        session.save(update_fields=[
            'status', 'room_ended_at', 'attendance_status', 'actual_duration_minutes',
        ])
    from apps.therapists.models import TherapyRoomSignal
    TherapyRoomSignal.objects.create(
        session=session,
        sender=request.user,
        signal_type=signal_type,
        payload=json.dumps(body.get('payload', {})),
    )
    return JsonResponse({
        'status': 'ok',
        'room_state': 'ended' if signal_type == 'end' else 'live',
    })
