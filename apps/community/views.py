from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.cache import cache
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.http import HttpResponse, HttpResponseNotFound, JsonResponse
from django.db import transaction
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.views.decorators.http import require_http_methods
from django.views.decorators.cache import never_cache
from django.utils.crypto import get_random_string
from django.utils import timezone
import json
import base64
import binascii
import mimetypes
import re

from django.contrib.auth import get_user_model
from django.db.models import Q
from .models import (
    CommunityPost, MediaAsset, PostMedia, PostComment, PostLike,
    CommunityMessage, AnonymousChatSession, AnonymousMessage, AIChatMessage, ChatBlacklist,
    AnonymousChatReport, CommunityBlock, GroupCounsellingRegistration,
    GroupCounsellingSession, PostBookmark,
)
from .moderation import analyze_chat_message, calculate_suspension_terms
from .livekit import LiveKitUnavailableError, issue_group_room_token, livekit_is_configured
from apps.accounts.models import UserActivityLog
from apps.administration.models import ContentModeration
from apps.notifications.models import Notification

User = get_user_model()
COMMUNITY_CATEGORIES = [
    'General',
    'Mental Health',
    'Mindfulness',
    'Anxiety & Stress',
    'Gratitude',
    'Academic and University Life',
    'Stress and Anxiety',
    'Relationships',
    'Self-Esteem and Confidence',
    'Loneliness and Social Connection',
    'Family Challenges',
    'Personal Growth',
    'Motivation and Encouragement',
    'Coping and Recovery',
]


def _user_avatar(user):
    try:
        avatar_url = user.avatar_display_url
    except AttributeError:
        avatar_url = None
    try:
        initial = (user.display_title or user.username)[0].upper()
    except AttributeError:
        initial = user.username[0].upper()
    return avatar_url, initial


def _blocked_user_ids(user):
    blocked_by_user = CommunityBlock.objects.filter(
        blocker=user,
    ).values_list('blocked_user_id', flat=True)
    blocking_user = CommunityBlock.objects.filter(
        blocked_user=user,
    ).values_list('blocker_id', flat=True)
    return set(blocked_by_user) | set(blocking_user)


def _get_active_blacklist(user):
    entry = ChatBlacklist.objects.filter(user=user, is_active=True).first()
    if entry and entry.is_currently_suspended():
        return entry
    return None


def _blacklist_and_kick_user(request, category, reason, triggered_message='', severity_score=50):
    existing = ChatBlacklist.objects.filter(user=request.user).first()
    previous_offenses = existing.offense_count if existing else 0
    terms = calculate_suspension_terms(severity_score, category, previous_offenses)

    entry, _created = ChatBlacklist.objects.update_or_create(
        user=request.user,
        defaults={
            'category': category or 'hate_speech',
            'reason': reason[:255],
            'triggered_message': (triggered_message or '')[:500],
            'offense_count': terms['offense_count'],
            'severity_score': severity_score,
            'suspended_until': terms['suspended_until'],
            'is_permanent': terms['is_permanent'],
            'is_active': True,
        },
    )
    User.objects.filter(pk=request.user.pk).update(
        last_active=timezone.now() - timezone.timedelta(hours=1)
    )
    UserActivityLog.objects.create(
        user=request.user,
        action='chat_blacklisted',
        details=(
            f"Suspended ({terms['duration_label']}) in Community Chat "
            f"[offense #{terms['offense_count']}, {entry.category}]: {entry.reason}"
        ),
        ip_address=request.META.get('REMOTE_ADDR'),
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
    )
    ContentModeration.objects.create(
        content_type='comment',
        content_id=request.user.id,
        reported_by=request.user,
        reason=f"Auto-suspended in Community Chat ({entry.category} • {terms['duration_label']})",
        description=f'{entry.reason}\nMessage: {(triggered_message or "")[:400]}',
        status='escalated',
    )
    return entry, terms


def _get_online_users(current_user):
    """Return all currently online users across Zenalyze with their set usernames."""
    now = timezone.now()
    if not _get_active_blacklist(current_user):
        User.objects.filter(pk=current_user.pk).update(last_active=now)
    cutoff = now - timezone.timedelta(minutes=10)
    blacklisted_ids = ChatBlacklist.objects.filter(is_active=True).values_list('user_id', flat=True)
    online_qs = (
        User.objects
        .filter(is_active=True)
        .exclude(pk__in=blacklisted_ids)
        .exclude(pk__in=_blocked_user_ids(current_user))
        .filter(Q(last_active__gte=cutoff) | Q(pk=current_user.pk))
        .order_by('-last_active', 'username')[:100]
    )
    users = []
    self_entry = None
    for u in online_qs:
        avatar_url, avatar_initial = _user_avatar(u)
        preferred = (u.display_name or '').strip()
        entry = {
            'id': u.id,
            'username': u.username,
            'display_name': preferred or u.username,
            'preferred_label': f"{preferred} (@{u.username})" if preferred and preferred.lower() != u.username.lower() else f"@{u.username}",
            'avatar_url': avatar_url,
            'avatar_initial': avatar_initial,
            'is_self': u.pk == current_user.pk,
        }
        if entry['is_self']:
            self_entry = entry
        else:
            users.append(entry)
    if self_entry:
        users.insert(0, self_entry)
    return users


# ============ COMMUNITY FORUM & CHAT HUB ============

@login_required
def community_view(request):
    category = request.GET.get('category')
    active_tab = request.GET.get('tab', 'discussions')
    search_query = request.GET.get('q', '').strip()[:100]
    feed = request.GET.get('feed', 'recent')
    blocked_user_ids = _blocked_user_ids(request.user)
    posts = (
        CommunityPost.objects
        .filter(status='active')
        .filter(Q(moderation_status='visible') | Q(user=request.user, moderation_status='pending'))
        .exclude(user_id__in=blocked_user_ids)
        .select_related('user')
        .prefetch_related('media_items__media_asset', 'comments__user')
    )
    if category and category != 'all':
        posts = posts.filter(category=category)
    if search_query:
        posts = posts.filter(
            Q(title__icontains=search_query) | Q(content__icontains=search_query)
        )
    if feed == 'saved':
        posts = posts.filter(bookmarks__user=request.user)
    if feed == 'trending':
        posts = posts.filter(
            is_reported=False,
            created_at__gte=timezone.now() - timezone.timedelta(days=7),
        ).order_by('-comments_count', '-likes_count', '-created_at')
    user_liked_post_ids = list(
        PostLike.objects.filter(user=request.user).values_list('post_id', flat=True)
    )
    user_bookmarked_post_ids = list(
        PostBookmark.objects.filter(user=request.user).values_list('post_id', flat=True)
    )

    # Fetch recent community chat messages for embedded Community Chat tab
    cutoff = timezone.now() - timezone.timedelta(hours=48)
    chat_messages = list(
        CommunityMessage.objects
        .filter(created_at__gte=cutoff)
        .exclude(user_id__in=_blocked_user_ids(request.user))
        .select_related('user')
        .order_by('-created_at')[:60]
    )
    chat_messages.reverse()

    blacklist_entry = _get_active_blacklist(request.user)
    online_users = _get_online_users(request.user) if not blacklist_entry else []

    return render(request, 'community/community.html', {
        'posts': posts,
        'current_category': category,
        'search_query': search_query,
        'current_feed': feed,
        'user_liked_post_ids': user_liked_post_ids,
        'user_bookmarked_post_ids': user_bookmarked_post_ids,
        'community_categories': [(category, category) for category in COMMUNITY_CATEGORIES],
        'blocked_users': request.user.community_blocks_created.select_related('blocked_user'),
        'active_nav': 'community',
        'active_tab': active_tab,
        'chat_messages': [] if blacklist_entry else chat_messages,
        'online_users': online_users,
        'active_user_count': len(online_users),
        'is_chat_blacklisted': bool(blacklist_entry),
        'blacklist_entry': blacklist_entry,
    })


@login_required
def community_safety_view(request):
    return render(request, 'community/safety.html', {
        'active_nav': 'community_safety',
        'blocked_users': request.user.community_blocks_created.select_related('blocked_user'),
    })


@login_required
@require_POST
def block_community_user_view(request, user_id):
    blocked_user = get_object_or_404(User, id=user_id, is_active=True)
    if blocked_user.id == request.user.id:
        messages.error(request, 'You cannot block your own account.')
    else:
        CommunityBlock.objects.get_or_create(blocker=request.user, blocked_user=blocked_user)
        messages.success(request, 'This user is now blocked in Peer Support and Anonymous Chat.')
    return redirect('community:community')


@login_required
@require_POST
def unblock_community_user_view(request, user_id):
    CommunityBlock.objects.filter(blocker=request.user, blocked_user_id=user_id).delete()
    messages.success(request, 'User unblocked.')
    return redirect('community:community_safety')


@login_required
@require_POST
def toggle_post_bookmark_view(request, post_id):
    post = get_object_or_404(CommunityPost, id=post_id, status='active', moderation_status='visible')
    bookmark, created = PostBookmark.objects.get_or_create(post=post, user=request.user)
    if not created:
        bookmark.delete()
    return JsonResponse({'status': 'ok', 'saved': created})


@login_required
def group_counselling_view(request):
    current_view = request.GET.get('view', 'upcoming')
    sessions = GroupCounsellingSession.objects.select_related(
        'facilitator',
        'facilitator__user',
    ).prefetch_related('registrations')
    now = timezone.now()
    if current_view == 'history':
        sessions = sessions.filter(
            registrations__participant=request.user,
        ).filter(
            Q(status__in=['cancelled', 'completed'])
            | Q(status='scheduled', starts_at__lt=now)
        )
    else:
        current_view = 'upcoming'
        registration_window_cutoff = now - timezone.timedelta(minutes=30)
        sessions = sessions.filter(
            status='scheduled',
            facilitator__is_active=True,
            facilitator__is_verified=True,
        ).filter(
            Q(registration_deadline__gt=registration_window_cutoff)
            | Q(
                registration_deadline__isnull=True,
                starts_at__gt=registration_window_cutoff,
            )
        )
    category = request.GET.get('category', '')
    if category in dict(GroupCounsellingSession.CATEGORY_CHOICES):
        sessions = sessions.filter(category=category)
    query = request.GET.get('q', '').strip()[:100]
    if query:
        sessions = sessions.filter(Q(title__icontains=query) | Q(description__icontains=query))
    sessions = list(sessions)
    registrations = {
        registration.session_id: registration
        for registration in GroupCounsellingRegistration.objects.filter(
            participant=request.user,
            session__in=sessions,
        )
    }
    for session in sessions:
        session.user_registration = registrations.get(session.id)
        session.registration_open = session.registration_is_open(now)
        session.remove_from_listing_at = (
            session.registration_closes_at + timezone.timedelta(minutes=30)
        )
        session.live_room_open = (
            session.session_format == 'virtual'
            and _group_room_state(session, now) == 'live'
            and livekit_is_configured()
        )
    return render(request, 'community/group_counselling.html', {
        'active_nav': 'group_counselling',
        'sessions': sessions,
        'categories': GroupCounsellingSession.CATEGORY_CHOICES,
        'current_category': category,
        'search_query': query,
        'current_view': current_view,
        'now': now,
    })


@login_required
def group_counselling_detail_view(request, session_id):
    session = get_object_or_404(
        GroupCounsellingSession.objects.select_related('facilitator', 'facilitator__user'),
        id=session_id,
    )
    registration = GroupCounsellingRegistration.objects.filter(
        session=session,
        participant=request.user,
    ).first()
    can_manage = (
        request.user.is_admin_user
        or session.facilitator.user_id == request.user.id
    )
    has_access = bool(
        registration and registration.status in ('registered', 'attended')
    )
    can_join_room = bool(
        session.session_format == 'virtual'
        and session.status == 'scheduled'
        and (
            has_access
            or (
                session.facilitator.user_id == request.user.id
                and session.facilitator.is_active
                and session.facilitator.is_verified
            )
        )
        and session.starts_at + timezone.timedelta(minutes=session.duration_minutes) > timezone.now()
    )
    if session.session_format == 'virtual' and (
        session.status != 'scheduled' or (not has_access and not can_manage)
    ):
        meeting_url = ''
    else:
        meeting_url = session.virtual_meeting_url
    livekit_configured = livekit_is_configured()
    live_room_state = _group_room_state(session)
    now = timezone.now()
    return render(request, 'community/group_counselling_detail.html', {
        'active_nav': 'group_counselling',
        'session': session,
        'registration': registration,
        'now': now,
        'can_manage': can_manage,
        'meeting_url': meeting_url,
        'live_room_url': (
            reverse('community:group_counselling_room', args=[session.id])
            if can_join_room and livekit_configured
            else ''
        ),
        'live_room_state': live_room_state,
        'livekit_configured': livekit_configured,
        'registration_open': session.registration_is_open(now),
        'can_register': (
            session.registration_is_open(now)
            and not session.is_full
            and registration is None
        ),
        'can_cancel_registration': bool(
            registration
            and registration.status == 'registered'
            and session.starts_at > timezone.now()
            and not (
                livekit_configured
                and session.session_format == 'virtual'
                and live_room_state == 'live'
            )
        ),
        'resources': (
            [line.strip() for line in session.resources.splitlines() if line.strip()]
            if (has_access or can_manage) and session.status != 'cancelled'
            else []
        ),
    })


def _group_session_role(session, user):
    facilitator = session.facilitator
    if not facilitator.is_active or not facilitator.is_verified:
        return ''
    if facilitator.user_id == user.id:
        return 'facilitator'
    if session.registrations.filter(
        participant=user,
        status='registered',
    ).exists():
        return 'participant'
    return ''


def _group_room_state(session, now=None):
    now = now or timezone.now()
    room_opens_at = session.starts_at - timezone.timedelta(minutes=15)
    room_closes_at = session.starts_at + timezone.timedelta(minutes=session.duration_minutes)
    if session.status != 'scheduled' or now >= room_closes_at:
        return 'ended'
    if now < room_opens_at:
        return 'upcoming'
    return 'live'


@login_required
@never_cache
def group_counselling_room_view(request, session_id):
    session = get_object_or_404(
        GroupCounsellingSession.objects.select_related('facilitator', 'facilitator__user'),
        id=session_id,
        session_format='virtual',
    )
    role = _group_session_role(session, request.user)
    if not role:
        return redirect('community:group_counselling_detail', session_id=session.id)

    now = timezone.now()
    room_state = _group_room_state(session, now)
    if room_state == 'ended':
        raise PermissionDenied('This group session room is no longer available.')

    registration = None
    if role == 'participant':
        registration = GroupCounsellingRegistration.objects.get(
            session=session,
            participant=request.user,
            status='registered',
        )
        if registration.room_joined_at is None:
            registration.room_joined_at = timezone.now()
            registration.save(update_fields=['room_joined_at', 'updated_at'])

    facilitator_name = session.facilitator.name
    participant_name = (
        facilitator_name
        if role == 'facilitator'
        else (
            f'Anonymous participant {registration.id}'
            if registration.anonymous_to_participants
            else registration.attendee_name or request.user.display_title or 'Participant'
        )
    )
    return render(request, 'community/group_counselling_room.html', {
        'session': session,
        'role': role,
        'participant_name': participant_name,
        'is_anonymous_participant': bool(
            registration and registration.anonymous_to_participants
        ),
        'facilitator_name': facilitator_name,
        'admitted': role == 'facilitator' or bool(registration and registration.admitted_at),
        'room_state': room_state,
        'livekit_configured': livekit_is_configured(),
        'seconds_until_open': max(
            0,
            int((session.starts_at - timezone.timedelta(minutes=15) - now).total_seconds()),
        ),
        'seconds_until_end': max(
            0,
            int((session.starts_at + timezone.timedelta(minutes=session.duration_minutes) - now).total_seconds()),
        ),
        'token_url': reverse('community:group_counselling_room_token', args=[session.id]),
        'room_state_url': reverse('community:group_counselling_room_state', args=[session.id]),
        'admit_url': reverse('community:group_counselling_room_admit', args=[session.id]),
        'return_url': reverse('community:group_counselling_detail', args=[session.id]),
    })


@login_required
@never_cache
def group_counselling_room_state_api(request, session_id):
    session = get_object_or_404(
        GroupCounsellingSession.objects.select_related('facilitator', 'facilitator__user'),
        id=session_id,
        session_format='virtual',
    )
    role = _group_session_role(session, request.user)
    if not role:
        return JsonResponse({'error': 'You are not authorized to access this group room.'}, status=403)

    payload = {
        'role': role,
        'admitted': role == 'facilitator',
        'room_state': _group_room_state(session),
        'waiting_participants': [],
    }
    if role == 'participant':
        registration = GroupCounsellingRegistration.objects.get(
            session=session,
            participant=request.user,
            status='registered',
        )
        payload['admitted'] = registration.admitted_at is not None
    else:
        waiting = GroupCounsellingRegistration.objects.filter(
            session=session,
            status='registered',
            admitted_at__isnull=True,
        ).select_related('participant').order_by('created_at')
        payload['waiting_participants'] = [
            {
                'registration_id': registration.id,
                'name': (
                    registration.attendee_name
                    or registration.participant.display_title
                    or registration.participant.username
                ),
                'anonymous_to_participants': registration.anonymous_to_participants,
                'has_opened_room': registration.room_joined_at is not None,
            }
            for registration in waiting
        ]
    return JsonResponse(payload)


@login_required
@require_POST
@never_cache
def group_counselling_room_admit_api(request, session_id):
    with transaction.atomic():
        session = get_object_or_404(
            GroupCounsellingSession.objects.select_for_update().select_related('facilitator'),
            id=session_id,
            session_format='virtual',
        )
        if (
            session.facilitator.user_id != request.user.id
            or not session.facilitator.is_active
            or not session.facilitator.is_verified
        ):
            return JsonResponse({'error': 'Only the assigned facilitator can admit participants.'}, status=403)
        if session.status != 'scheduled' or timezone.now() >= (
            session.starts_at + timezone.timedelta(minutes=session.duration_minutes)
        ):
            return JsonResponse({'error': 'This group room is closed.'}, status=403)
        if request.POST.get('admit_all') == '1':
            registrations = list(
                GroupCounsellingRegistration.objects.select_for_update()
                .filter(
                    session=session,
                    status='registered',
                    admitted_at__isnull=True,
                )
                .select_related('participant')
                .order_by('created_at')
            )
            admitted_at = timezone.now()
            registration_ids = [registration.id for registration in registrations]
            if registration_ids:
                GroupCounsellingRegistration.objects.filter(
                    id__in=registration_ids,
                ).update(admitted_at=admitted_at, updated_at=admitted_at)
                room_link = reverse('community:group_counselling_room', args=[session.id])
                Notification.objects.bulk_create([
                    Notification(
                        user=registration.participant,
                        type='community',
                        title=f'You can join: {session.title}',
                        message='The facilitator has admitted you to the group room.',
                        link=room_link,
                        icon='people',
                    )
                    for registration in registrations
                ])
                for registration in registrations:
                    cache.delete(f'ctx_notifs_{registration.participant_id}')
            return JsonResponse({'status': 'ok', 'admitted_count': len(registration_ids)})
        registration_id = request.POST.get('registration_id')
        registration = get_object_or_404(
            GroupCounsellingRegistration.objects.select_for_update().select_related('participant'),
            id=registration_id,
            session=session,
            status='registered',
        )
        if registration.admitted_at is None:
            registration.admitted_at = timezone.now()
            registration.save(update_fields=['admitted_at', 'updated_at'])
            Notification.objects.create(
                user=registration.participant,
                type='community',
                title=f'You can join: {session.title}',
                message='The facilitator has admitted you to the group room.',
                link=reverse('community:group_counselling_room', args=[session.id]),
                icon='people',
            )
            cache.delete(f'ctx_notifs_{registration.participant_id}')

    return JsonResponse({'status': 'ok', 'admitted': True})


@login_required
@require_POST
@never_cache
def group_counselling_room_token_api(request, session_id):
    session = get_object_or_404(
        GroupCounsellingSession.objects.select_related('facilitator', 'facilitator__user'),
        id=session_id,
        session_format='virtual',
    )
    role = _group_session_role(session, request.user)
    if not role:
        return JsonResponse({'error': 'You are not authorized to join this group session.'}, status=403)
    registration = None
    if role == 'participant':
        registration = GroupCounsellingRegistration.objects.filter(
            session=session,
            participant=request.user,
            status='registered',
            admitted_at__isnull=False,
        ).first()
        if registration is None:
            return JsonResponse({'error': 'The facilitator has not admitted you to the room yet.'}, status=403)
    if not livekit_is_configured():
        return JsonResponse({'error': 'Live video is not configured for this service yet.'}, status=503)
    if _group_room_state(session) != 'live':
        return JsonResponse({'error': 'The live room is available from 15 minutes before the scheduled start until the session ends.'}, status=403)

    participant_name = (
        session.facilitator.name
        if role == 'facilitator'
        else None
    )
    if role == 'participant':
        if registration.anonymous_to_participants:
            participant_name = f'Anonymous participant {registration.id}'
        else:
            participant_name = ' '.join(
                (request.POST.get('preferred_name') or '').split()
            )
            if not participant_name or not re.fullmatch(r"[\w .'-]{1,30}", participant_name):
                return JsonResponse(
                    {'error': 'Enter a short display name using up to 30 letters or characters.'},
                    status=400,
                )
    try:
        token = issue_group_room_token(session, request.user, role, display_name=participant_name)
    except LiveKitUnavailableError as error:
        return JsonResponse({'error': str(error)}, status=503)

    if role == 'facilitator' and session.room_started_at is None:
        session.room_started_at = timezone.now()
        session.save(update_fields=['room_started_at', 'updated_at'])

    return JsonResponse({
        'server_url': settings.LIVEKIT_URL,
        'token': token,
        'participant_name': participant_name,
        'role': role,
    })


@login_required
@require_POST
def register_group_counselling_view(request, session_id):
    with transaction.atomic():
        session = get_object_or_404(
            GroupCounsellingSession.objects.select_for_update().select_related('facilitator'),
            id=session_id,
        )
        now = timezone.now()
        if session.status != 'scheduled' or not session.registration_is_open(now):
            messages.error(request, 'Registration is closed for this group session.')
            return redirect('community:group_counselling_detail', session_id=session.id)

        registration = GroupCounsellingRegistration.objects.filter(
            session=session,
            participant=request.user,
        ).first()
        if registration and registration.status == 'registered':
            messages.info(request, 'You are already registered for this group session.')
            return redirect('community:group_counselling_detail', session_id=session.id)
        if registration and registration.status in ('attended', 'absent'):
            messages.error(request, 'Your attendance has already been recorded.')
            return redirect('community:group_counselling_detail', session_id=session.id)

        if session.is_full:
            messages.error(request, 'This group is full. Please choose another session.')
            return redirect('community:group_counselling_detail', session_id=session.id)

        attendee_name = (
            request.POST.get('attendee_name')
            or request.user.display_title
            or request.user.username
        ).strip()
        attendee_email = (
            request.POST.get('attendee_email')
            or request.user.email
        ).strip()
        if not attendee_name or len(attendee_name) > 150:
            messages.error(request, 'Enter a name of up to 150 characters for the session attendance list.')
            return redirect('community:group_counselling_detail', session_id=session.id)
        try:
            validate_email(attendee_email)
        except ValidationError:
            messages.error(request, 'Enter a valid email address for the session attendance list.')
            return redirect('community:group_counselling_detail', session_id=session.id)
        anonymous_to_participants = request.POST.get('anonymous_to_participants') in ('1', 'true', 'on')

        if registration:
            registration.status = 'registered'
            registration.admitted_at = None
            registration.room_joined_at = None
            registration.start_reminder_sent_at = None
            registration.attendee_name = attendee_name
            registration.attendee_email = attendee_email
            registration.anonymous_to_participants = anonymous_to_participants
            registration.save(update_fields=[
                'status',
                'admitted_at',
                'room_joined_at',
                'start_reminder_sent_at',
                'attendee_name',
                'attendee_email',
                'anonymous_to_participants',
                'updated_at',
            ])
        else:
            GroupCounsellingRegistration.objects.create(
                session=session,
                participant=request.user,
                status='registered',
                attendee_name=attendee_name,
                attendee_email=attendee_email,
                anonymous_to_participants=anonymous_to_participants,
            )

        registration_link = (
            reverse('community:group_counselling_room', args=[session.id])
            if session.session_format == 'virtual'
            else reverse('community:group_counselling_detail', args=[session.id])
        )
        Notification.objects.create(
            user=request.user,
            type='community',
            title=f'Registration confirmed: {session.title}',
            message=(
                f'You are registered for {session.title} on '
                f'{timezone.localtime(session.starts_at).strftime("%b %d, %Y at %I:%M %p")}. '
                'Open the session link to enter the room when it becomes available.'
            ),
            link=registration_link,
            icon='people',
        )
        cache.delete(f'ctx_notifs_{request.user.pk}')
        if session.facilitator.user_id:
            Notification.objects.create(
                user=session.facilitator.user,
                type='community',
                title=f'New group participant: {session.title}',
                message=(
                    f'{attendee_name} registered for your group session.'
                    + (
                        ' They chose to appear anonymously to other participants.'
                        if anonymous_to_participants
                        else ''
                    )
                ),
                link=(
                    reverse('community:group_counselling_room', args=[session.id])
                    if session.session_format == 'virtual'
                    else reverse('professional_portal:groups')
                ),
                icon='people',
            )
            cache.delete(f'ctx_notifs_{session.facilitator.user_id}')
    return redirect('community:group_counselling_detail', session_id=session.id)


@login_required
@require_POST
def cancel_group_registration_view(request, session_id):
    registration = get_object_or_404(
        GroupCounsellingRegistration.objects.select_related('session'),
        session_id=session_id,
        participant=request.user,
        status='registered',
    )
    if (
        registration.session.starts_at <= timezone.now()
        or (
            livekit_is_configured()
            and registration.session.session_format == 'virtual'
            and _group_room_state(registration.session) == 'live'
        )
    ):
        messages.error(request, 'You can no longer cancel this group registration.')
    else:
        registration.status = 'cancelled'
        registration.save(update_fields=['status', 'updated_at'])
        Notification.objects.create(
            user=request.user,
            type='community',
            title=f'Group registration cancelled: {registration.session.title}',
            message='Your registration for this group counselling session has been cancelled.',
            link=f'/group-counselling/{registration.session_id}/',
            icon='calendar-x',
        )
        Notification.objects.create(
            user=registration.session.facilitator.user,
            type='community',
            title=f'Participant cancelled: {registration.session.title}',
            message=f'{request.user.display_title or request.user.username} cancelled their group registration.',
            link='/pro/groups/',
            icon='calendar-x',
        )
        messages.success(request, 'Your group registration has been cancelled.')
    return redirect('community:group_counselling_detail', session_id=session_id)


@login_required
@require_POST
def group_feedback_view(request, session_id):
    registration = get_object_or_404(
        GroupCounsellingRegistration.objects.select_related('session'),
        session_id=session_id,
        participant=request.user,
        status__in=['attended', 'absent'],
    )
    registration.private_feedback = request.POST.get('feedback', '').strip()[:4000]
    registration.save(update_fields=['private_feedback', 'updated_at'])
    messages.success(request, 'Your private feedback has been saved.')
    return redirect('community:group_counselling_detail', session_id=session_id)


@login_required
def support_matching_view(request):
    return render(request, 'community/support_matching.html', {
        'active_nav': 'support_matching',
    })


@login_required
@require_POST
def create_post_view(request):
    title = request.POST.get('title', '').strip()
    content = request.POST.get('content', '').strip()
    category = request.POST.get('category', 'Personal Growth').strip()
    if category not in COMMUNITY_CATEGORIES:
        messages.error(request, 'Choose a supported Peer Support category.')
        return redirect('community:community')
    is_anonymous = 'is_anonymous' in request.POST
    uploads = request.FILES.getlist('media_files')
    image_extensions = {'jpg', 'jpeg', 'png', 'gif', 'webp'}
    video_extensions = {'mp4', 'webm', 'ogv', 'mov'}

    if not content and not uploads:
        messages.error(request, 'Add a reflection or attach media before posting.')
        return redirect('community:community')
    if len(uploads) > 6:
        messages.error(request, 'You can attach up to six images to one post.')
        return redirect('community:community')

    media_types = []
    for upload in uploads:
        extension = upload.name.rsplit('.', 1)[-1].lower() if '.' in upload.name else ''
        if extension in image_extensions:
            media_types.append('image')
            if upload.size > 10 * 1024 * 1024:
                messages.error(request, 'Images must be 10 MB or smaller.')
                return redirect('community:community')
        elif extension in video_extensions:
            media_types.append('video')
            if upload.size > 200 * 1024 * 1024:
                messages.error(request, 'Videos must be 200 MB or smaller.')
                return redirect('community:community')
        else:
            messages.error(request, 'Attach supported image files or MP4, WebM, OGV, or MOV video.')
            return redirect('community:community')

    if media_types and (media_types.count('video') > 1 or ('video' in media_types and len(media_types) > 1)):
        messages.error(request, 'A post can contain up to six images or one video, not both.')
        return redirect('community:community')

    if uploads:
        hour_ago = timezone.now() - timezone.timedelta(hours=1)
        recent_media_posts = CommunityPost.objects.filter(
            user=request.user,
            created_at__gte=hour_ago,
            media_items__isnull=False,
        ).distinct().count()
        if recent_media_posts >= 5:
            messages.error(request, 'You have reached the limit of five media posts per hour.')
            return redirect('community:community')

    with transaction.atomic():
        post = CommunityPost.objects.create(
            user=request.user,
            title=title[:255],
            content=content,
            category=category,
            is_anonymous=is_anonymous,
            moderation_status='visible',
        )
        if uploads:
            assets_to_create = []
            for upload, asset_type in zip(uploads, media_types):
                raw_bytes = upload.read()
                guessed_type = (
                    getattr(upload, 'content_type', '')
                    or mimetypes.guess_type(upload.name)[0]
                    or 'application/octet-stream'
                )
                assets_to_create.append(MediaAsset(
                    asset_type=asset_type,
                    file_data=raw_bytes,
                    content_type=guessed_type[:100],
                    original_filename=upload.name[:255],
                    uploaded_by=request.user,
                    processing_status='ready',
                ))
            created_assets = MediaAsset.objects.bulk_create(assets_to_create)
            PostMedia.objects.bulk_create([
                PostMedia(post=post, media_asset=asset, position=position)
                for position, asset in enumerate(created_assets)
            ])
            ContentModeration.objects.create(
                content_type='post',
                content_id=post.id,
                reported_by=request.user,
                reason='Community media requires review',
                description=f'{len(uploads)} media attachment(s) are awaiting moderator review.',
            )

    from django.core.cache import cache
    cache.delete('ctx_community_stats')

    success_msg = 'Your story has been published.'
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({
            'status': 'ok',
            'post_id': post.id,
            'moderation_status': post.moderation_status,
            'message': success_msg,
        })
    messages.success(request, success_msg)
    return redirect('community:community')


def serve_media_asset_view(request, asset_id):
    """Serve database-backed community photo/video attachments with Range support."""
    asset = get_object_or_404(MediaAsset, id=asset_id)
    if not asset.file_data:
        if asset.file:
            return redirect(asset.file.url)
        return HttpResponseNotFound()

    data = bytes(asset.file_data)
    total_len = len(data)
    content_type = asset.content_type or 'application/octet-stream'
    range_header = request.META.get('HTTP_RANGE', '').strip()

    if range_header.startswith('bytes='):
        range_spec = range_header[6:].split(',')[0].strip()
        start_str, _, end_str = range_spec.partition('-')
        try:
            start = int(start_str) if start_str else 0
            end = int(end_str) if end_str else total_len - 1
            start = max(0, min(start, total_len - 1))
            end = max(start, min(end, total_len - 1))
            chunk = data[start:end + 1]
            response = HttpResponse(chunk, status=206, content_type=content_type)
            response['Content-Range'] = f'bytes {start}-{end}/{total_len}'
            response['Content-Length'] = str(len(chunk))
            response['Accept-Ranges'] = 'bytes'
            response['Cache-Control'] = 'public, max-age=86400'
            return response
        except ValueError:
            pass

    response = HttpResponse(data, content_type=content_type)
    response['Content-Length'] = str(total_len)
    response['Accept-Ranges'] = 'bytes'
    response['Cache-Control'] = 'public, max-age=86400'
    return response


@login_required
@require_POST
def report_post_view(request, post_id):
    post = get_object_or_404(CommunityPost, id=post_id, status='active', moderation_status='visible')
    if post.user_id == request.user.id:
        messages.error(request, 'You cannot report your own post.')
        return redirect(f'/community/#post-{post.id}')

    existing_report = ContentModeration.objects.filter(
        content_type='post',
        content_id=post.id,
        reported_by=request.user,
        status='pending',
    ).exists()
    if not existing_report:
        ContentModeration.objects.create(
            content_type='post',
            content_id=post.id,
            reported_by=request.user,
            reason='Community post reported',
            description=request.POST.get('reason', '').strip()[:2000],
        )
        post.is_reported = True
        post.report_count += 1
        post.save(update_fields=['is_reported', 'report_count'])
        messages.success(request, 'The post was sent to the moderation queue.')
    else:
        messages.info(request, 'You have already reported this post.')
    return redirect(f'/community/#post-{post.id}')


@login_required
@require_POST
def add_comment_view(request, post_id):
    post = get_object_or_404(
        CommunityPost.objects.exclude(user_id__in=_blocked_user_ids(request.user)),
        id=post_id,
        status='active',
        moderation_status='visible',
    )
    content = request.POST.get('content', '').strip()
    is_anonymous = 'is_anonymous' in request.POST
    if content:
        PostComment.objects.create(post=post, user=request.user, content=content, is_anonymous=is_anonymous)
        post.comments_count = post.comments.count()
        post.save(update_fields=['comments_count'])
    return redirect(f"/community/#post-{post.id}")


@login_required
@require_POST
def like_post_api(request, post_id):
    post = get_object_or_404(
        CommunityPost.objects.exclude(user_id__in=_blocked_user_ids(request.user)),
        id=post_id,
        status='active',
        moderation_status='visible',
    )
    like_obj = PostLike.objects.filter(post=post, user=request.user).first()
    if like_obj:
        like_obj.delete()
        liked = False
    else:
        PostLike.objects.create(post=post, user=request.user)
        liked = True
    count = post.likes.count()
    post.likes_count = count
    post.save(update_fields=['likes_count'])
    return JsonResponse({'status': 'ok', 'likes_count': count, 'liked': liked})


# ============ COMMUNITY CHAT (PUBLIC LIVE ROOM) ============

@login_required
def live_chat_view(request):
    """Dedicated full-page Community Chat room"""
    blacklist_entry = _get_active_blacklist(request.user)
    if blacklist_entry:
        return render(request, 'community/live_chat.html', {
            'active_nav': 'community_chat',
            'messages': [],
            'online_users': [],
            'active_user_count': 0,
            'is_chat_blacklisted': True,
            'blacklist_entry': blacklist_entry,
        })

    cutoff = timezone.now() - timezone.timedelta(hours=48)
    chat_messages = list(
        CommunityMessage.objects
        .filter(created_at__gte=cutoff)
        .exclude(user_id__in=_blocked_user_ids(request.user))
        .select_related('user')
        .order_by('-created_at')[:60]
    )
    chat_messages.reverse()

    online_users = _get_online_users(request.user)

    return render(request, 'community/live_chat.html', {
        'active_nav': 'community_chat',
        'messages': chat_messages,
        'online_users': online_users,
        'active_user_count': len(online_users),
        'is_chat_blacklisted': False,
        'blacklist_entry': None,
    })


@login_required
def chat_messages_api(request):
    blacklist_entry = _get_active_blacklist(request.user)
    if blacklist_entry:
        return JsonResponse({
            'status': 'blacklisted',
            'kicked': True,
            'reason': blacklist_entry.reason,
            'message': 'You have been removed and blacklisted from Community Chat for violating safety guidelines.',
        }, status=403)

    since_id = request.GET.get('since', 0)
    try:
        since_id = int(since_id)
    except (ValueError, TypeError):
        since_id = 0

    if since_id:
        msgs = (
            CommunityMessage.objects
            .filter(id__gt=since_id)
            .exclude(user_id__in=_blocked_user_ids(request.user))
            .select_related('user')
            .order_by('created_at')[:80]
        )
    else:
        cutoff = timezone.now() - timezone.timedelta(hours=48)
        msgs = (
            CommunityMessage.objects
            .filter(created_at__gte=cutoff)
            .exclude(user_id__in=_blocked_user_ids(request.user))
            .select_related('user')
            .order_by('created_at')[:80]
        )

    out = []
    for m in msgs:
        avatar_url, avatar_initial = _user_avatar(m.user)
        out.append({
            'id': m.id,
            'author': m.user.username,
            'username': m.user.username,
            'avatar_url': avatar_url,
            'avatar_initial': avatar_initial,
            'message': m.message,
            'is_mine': m.user == request.user,
            'time': m.created_at.strftime('%I:%M %p'),
            'date': m.created_at.strftime('%b %d'),
            'timestamp': m.created_at.isoformat(),
        })

    last_id = out[-1]['id'] if out else since_id
    return JsonResponse({'status': 'ok', 'messages': out, 'last_id': last_id})


@login_required
@require_POST
def send_chat_message_api(request):
    blacklist_entry = _get_active_blacklist(request.user)
    if blacklist_entry:
        return JsonResponse({
            'status': 'blacklisted',
            'kicked': True,
            'reason': blacklist_entry.reason,
            'message': 'You have been removed and blacklisted from Community Chat for violating safety guidelines.',
        }, status=403)

    try:
        data = json.loads(request.body)
        msg_text = data.get('message', '').strip()
    except Exception:
        msg_text = request.POST.get('message', '').strip()

    if not msg_text:
        return JsonResponse({'status': 'error', 'message': 'Empty message'}, status=400)
    if len(msg_text) > 1000:
        return JsonResponse({'status': 'error', 'message': 'Message too long (max 1000 chars)'}, status=400)

    # Intelligent hate speech, harassment & threat moderation check
    moderation = analyze_chat_message(msg_text)
    if moderation.is_violation:
        entry, terms = _blacklist_and_kick_user(
            request,
            category=moderation.category,
            reason=moderation.reason,
            triggered_message=msg_text,
            severity_score=moderation.score,
        )
        return JsonResponse({
            'status': 'blacklisted',
            'kicked': True,
            'is_permanent': entry.is_permanent,
            'offense_count': entry.offense_count,
            'duration_label': terms['duration_label'],
            'suspended_until': entry.suspended_until.isoformat() if entry.suspended_until else None,
            'category': entry.category,
            'reason': entry.reason,
            'message': (
                'You have been permanently blocked from Zenalyze pending admin review due to repeated violations.'
                if entry.is_permanent
                else f"You have been suspended from Zenalyze for {terms['duration_label']}."
            ),
        }, status=403)

    msg = CommunityMessage.objects.create(user=request.user, message=msg_text, message_type='text')
    avatar_url, avatar_initial = _user_avatar(request.user)
    return JsonResponse({
        'status': 'ok',
        'message': {
            'id': msg.id,
            'author': request.user.username,
            'username': request.user.username,
            'avatar_url': avatar_url,
            'avatar_initial': avatar_initial,
            'message': msg.message,
            'is_mine': True,
            'time': msg.created_at.strftime('%I:%M %p'),
            'date': msg.created_at.strftime('%b %d'),
            'timestamp': msg.created_at.isoformat(),
        }
    })


@login_required
@never_cache
def online_users_api(request):
    blacklist_entry = _get_active_blacklist(request.user)
    if blacklist_entry:
        return JsonResponse({
            'status': 'blacklisted',
            'kicked': True,
            'reason': blacklist_entry.reason,
        }, status=403)
    users = _get_online_users(request.user)
    return JsonResponse({'status': 'ok', 'online_users': users, 'count': len(users)})


# ============ PRIVATE ANONYMOUS 1-ON-1 CHAT ============

def _q_participant(user):
    from django.db.models import Q
    return Q(participant1=user) | Q(participant2=user)


def models_q_participant(user):
    return _q_participant(user)


ANON_TOPICS = [
    {
        'id': 'Academic pressure',
        'label': 'Academic pressure',
        'icon': '📚',
        'desc': 'Study demands, exams, and campus life',
        'badge_class': 'bg-primary'
    },
    {
        'id': 'Financial struggles',
        'label': 'Financial struggles',
        'icon': '💸',
        'desc': 'Money worries and financial uncertainty',
        'badge_class': 'bg-success'
    },
    {
        'id': 'Relationships and friendships',
        'label': 'Relationships and friendships',
        'icon': '💞',
        'desc': 'Heartbreak, friendship changes, and connection',
        'badge_class': 'bg-danger'
    },
    {
        'id': 'Family challenges',
        'label': 'Family challenges',
        'icon': '🏡',
        'desc': 'Family relationships and responsibilities',
        'badge_class': 'bg-warning'
    },
    {
        'id': 'Career uncertainty',
        'label': 'Career uncertainty',
        'icon': '🧭',
        'desc': 'Work, career choices, and what comes next',
        'badge_class': 'bg-primary'
    },
    {
        'id': 'Loneliness and isolation',
        'label': 'Loneliness and isolation',
        'icon': '🌱',
        'desc': 'Feeling alone or finding a sense of belonging',
        'badge_class': 'bg-info'
    },
    {
        'id': 'Health-related challenges',
        'label': 'Health-related challenges',
        'icon': '🌿',
        'desc': 'Coping with changes or concerns about health',
        'badge_class': 'bg-success'
    },
    {
        'id': 'Trauma and past experiences',
        'label': 'Trauma and past experiences',
        'icon': '🕊️',
        'desc': 'Making sense of difficult past experiences',
        'badge_class': 'bg-secondary'
    },
    {
        'id': 'Anxiety and constant worrying',
        'label': 'Anxiety and constant worrying',
        'icon': '🧠',
        'desc': 'Racing thoughts, panic, or feeling overwhelmed',
        'badge_class': 'bg-primary'
    },
    {
        'id': 'Grief and loss',
        'label': 'Grief and loss',
        'icon': '🕯️',
        'desc': 'Coping with loss and major life changes',
        'badge_class': 'bg-dark'
    },
    {
        'id': 'Self-esteem and self-confidence',
        'label': 'Self-esteem and self-confidence',
        'icon': '✨',
        'desc': 'Building confidence and a kinder self-view',
        'badge_class': 'bg-info'
    },
    {
        'id': 'Bullying and social pressure',
        'label': 'Bullying and social pressure',
        'icon': '🤝',
        'desc': 'Difficult social situations and peer pressure',
        'badge_class': 'bg-warning'
    },
    {
        'id': 'Burnout and emotional exhaustion',
        'label': 'Burnout and emotional exhaustion',
        'icon': '🌤️',
        'desc': 'Feeling depleted by ongoing demands',
        'badge_class': 'bg-secondary'
    },
    {
        'id': 'Substance use and recovery',
        'label': 'Substance use and recovery',
        'icon': '🌼',
        'desc': 'Substance use, recovery, or supporting someone',
        'badge_class': 'bg-success'
    },
    {
        'id': 'Other challenges',
        'label': 'Other challenges',
        'icon': '💬',
        'desc': 'Something else you would like to talk about',
        'badge_class': 'bg-primary'
    },
    {
        'id': 'General Support',
        'label': 'General support',
        'icon': '🌸',
        'desc': 'A kind listening ear for whatever is on your mind',
        'badge_class': 'bg-info'
    },
]

ANON_SUPPORT_PREFERENCES = {
    'open': 'Open to whatever feels helpful',
    'listen': 'Mostly a listening ear',
    'shared_experience': 'Share experiences and encouragement',
    'practical_encouragement': 'Gentle ideas and encouragement',
}


@login_required
@never_cache
def anonymous_chat_view(request):
    """Issue-matched peer chat with browser-held message keys."""
    active_session = (
        AnonymousChatSession.objects
        .filter(status__in=['waiting', 'active'])
        .filter(_q_participant(request.user))
        .first()
    )
    if active_session and _expire_inactive_anon_session(active_session):
        active_session = None
    is_creator = False
    if active_session:
        is_creator = (request.user == active_session.participant1)

    return render(request, 'community/anonymous_chat.html', {
        'active_session': active_session,
        'messages': [],
        'is_creator': is_creator,
        'active_nav': 'anonymous_chat',
        'anon_topics': ANON_TOPICS,
        'anon_support_preferences': ANON_SUPPORT_PREFERENCES,
    })


def _end_anon_session(session):
    session.messages.all().delete()
    session.status = 'ended'
    session.ended_at = timezone.now()
    session.topic = ''
    session.participant1_topics = []
    session.participant2_topics = []
    session.participant1_support_preference = 'open'
    session.participant2_support_preference = 'open'
    session.participant1_public_key = ''
    session.participant2_public_key = ''
    session.participant1_typing_at = None
    session.participant2_typing_at = None
    session.save(update_fields=[
        'status',
        'ended_at',
        'topic',
        'participant1_topics',
        'participant2_topics',
        'participant1_support_preference',
        'participant2_support_preference',
        'participant1_public_key',
        'participant2_public_key',
        'participant1_typing_at',
        'participant2_typing_at',
    ])


def _wipe_and_end_user_anon_sessions(user):
    """End any active/waiting anonymous sessions for user and wipe their messages."""
    existing_sessions = list(
        AnonymousChatSession.objects
        .filter(status__in=['waiting', 'active'])
        .filter(_q_participant(user))
    )
    for session in existing_sessions:
        _end_anon_session(session)


def _expire_inactive_anon_session(session):
    last_activity = session.last_activity_at or session.created_at
    if session.status in ('waiting', 'active') and last_activity <= timezone.now() - timezone.timedelta(minutes=30):
        _end_anon_session(session)
        return True
    return False


def _requested_anon_topics(request):
    allowed_topics = {item['id'] for item in ANON_TOPICS}
    requested_topics = request.POST.getlist('topics') or [request.POST.get('topic', '')]
    topics = list(dict.fromkeys(topic for topic in requested_topics if topic in allowed_topics))
    main_topic = request.POST.get('topic', '').strip()
    if main_topic not in allowed_topics:
        main_topic = topics[0] if topics else ''
    if main_topic not in topics:
        if main_topic:
            topics.insert(0, main_topic)
    return topics, main_topic


def _support_preference(request):
    value = request.POST.get('support_preference', 'open')
    return value if value in ANON_SUPPORT_PREFERENCES else 'open'


def _previous_anon_peers(user):
    sessions = AnonymousChatSession.objects.filter(
        Q(participant1=user, participant2__isnull=False)
        | Q(participant2=user, participant1__isnull=False)
    ).values_list('participant1_id', 'participant2_id')
    return {
        participant2_id if participant1_id == user.id else participant1_id
        for participant1_id, participant2_id in sessions
    }


def _compatible_anon_preferences(first, second):
    return first == second or 'open' in (first, second)


@login_required
@require_POST
def match_anon_chat(request):
    """Pair active peers who share at least one selected challenge."""
    topics, topic = _requested_anon_topics(request)
    if not topics:
        messages.error(request, 'Choose at least one topic to find a peer.')
        return redirect('community:anonymous_chat')
    support_preference = _support_preference(request)
    blocked_user_ids = _blocked_user_ids(request.user)
    previous_peer_ids = _previous_anon_peers(request.user)

    with transaction.atomic():
        _wipe_and_end_user_anon_sessions(request.user)

        cutoff = timezone.now() - timezone.timedelta(minutes=30)
        waiting_sessions = (
            AnonymousChatSession.objects
            .select_for_update()
            .filter(status='waiting', created_at__gte=cutoff, participant2__isnull=True)
            .exclude(participant1=request.user)
            .order_by('created_at')
        )
        selected_topics = set(topics)
        waiting_session = None
        compatible_candidate = None
        for candidate in waiting_sessions.iterator():
            if candidate.participant1_id in blocked_user_ids or candidate.participant1_id in previous_peer_ids:
                continue
            candidate_topics = set(candidate.participant1_topics or [candidate.topic])
            if not selected_topics.intersection(candidate_topics):
                continue
            if _compatible_anon_preferences(candidate.participant1_support_preference, support_preference):
                waiting_session = candidate
                break
            if compatible_candidate is None:
                compatible_candidate = candidate
        waiting_session = waiting_session or compatible_candidate

        if waiting_session:
            waiting_session.participant2 = request.user
            waiting_session.participant2_topics = topics
            waiting_session.participant2_support_preference = support_preference
            waiting_session.status = 'active'
            waiting_session.ended_at = None
            waiting_session.last_activity_at = timezone.now()
            waiting_session.save(update_fields=[
                'participant2',
                'participant2_topics',
                'participant2_support_preference',
                'status',
                'ended_at',
                'last_activity_at',
            ])
        else:
            code = get_random_string(6).upper()
            AnonymousChatSession.objects.create(
                session_code=code,
                participant1=request.user,
                status='waiting',
                topic=topic,
                participant1_topics=topics,
                participant1_support_preference=support_preference,
                last_activity_at=timezone.now(),
            )

    return redirect('community:anonymous_chat')


@login_required
@require_POST
def start_anon_chat(request):
    """Create a private room with a shared code and selected challenges."""
    topics, topic = _requested_anon_topics(request)
    if not topics:
        messages.error(request, 'Choose at least one topic to find a peer.')
        return redirect('community:anonymous_chat')
    support_preference = _support_preference(request)
    with transaction.atomic():
        _wipe_and_end_user_anon_sessions(request.user)
        code = get_random_string(6).upper()
        AnonymousChatSession.objects.create(
            session_code=code,
            participant1=request.user,
            status='waiting',
            topic=topic,
            participant1_topics=topics,
            participant1_support_preference=support_preference,
            last_activity_at=timezone.now(),
        )
    return redirect('community:anonymous_chat')


@login_required
@require_POST
def join_anon_chat(request):
    """Join a private room by code."""
    code = request.POST.get('session_code', '').strip().upper()
    with transaction.atomic():
        session = AnonymousChatSession.objects.select_for_update().filter(session_code=code, status='waiting', participant2__isnull=True).first()
        if session and session.participant1 != request.user and session.participant1_id not in _blocked_user_ids(request.user):
            _wipe_and_end_user_anon_sessions(request.user)
            session.participant2 = request.user
            session.participant2_topics = [session.topic]
            session.participant2_support_preference = _support_preference(request)
            session.status = 'active'
            session.ended_at = None
            session.last_activity_at = timezone.now()
            session.save(update_fields=[
                'participant2',
                'participant2_topics',
                'participant2_support_preference',
                'status',
                'ended_at',
                'last_activity_at',
            ])
        elif session and session.participant1_id in _blocked_user_ids(request.user):
            messages.error(request, 'You cannot join a room with a blocked user.')
    return redirect('community:anonymous_chat')


@login_required
@require_POST
def block_anon_peer_view(request, session_code):
    session = get_object_or_404(AnonymousChatSession, session_code=session_code)
    if request.user not in (session.participant1, session.participant2) or not session.participant2_id:
        return HttpResponse(status=403)
    peer = session.participant2 if request.user == session.participant1 else session.participant1
    CommunityBlock.objects.get_or_create(blocker=request.user, blocked_user=peer)
    _end_anon_session(session)
    messages.success(request, 'The peer has been blocked. This conversation was ended and wiped.')
    return redirect('community:anonymous_chat')


@login_required
@require_POST
def report_anon_peer_view(request, session_code):
    session = get_object_or_404(AnonymousChatSession, session_code=session_code)
    if request.user not in (session.participant1, session.participant2) or not session.participant2_id:
        return HttpResponse(status=403)
    peer = session.participant2 if request.user == session.participant1 else session.participant1
    reason = request.POST.get('reason', '').strip()
    if reason not in ('harassment', 'unsafe_content', 'personal_information', 'other'):
        messages.error(request, 'Choose a reason for the report.')
        return redirect('community:anonymous_chat')
    AnonymousChatReport.objects.create(
        session=session,
        reporter=request.user,
        reported_user=peer,
        reason=reason,
        details=request.POST.get('details', '').strip()[:2000],
    )
    ContentModeration.objects.create(
        content_type='anonymous_chat',
        content_id=session.id,
        reported_by=request.user,
        reason=f'Anonymous peer chat report: {reason}',
        description=request.POST.get('details', '').strip()[:2000],
        status='pending',
    )
    _end_anon_session(session)
    messages.success(request, 'Your report was sent to moderators. The conversation was ended and wiped.')
    return redirect('community:anonymous_chat')


@login_required
@require_POST
def end_anon_chat(request, session_code):
    """End private session and always wipe all messages for zero-trace privacy."""
    session = AnonymousChatSession.objects.filter(session_code=session_code).first()
    if session and (request.user == session.participant1 or request.user == session.participant2):
        _end_anon_session(session)
    return redirect('community:anonymous_chat')


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def anon_chat_key_exchange_api(request, session_code):
    session = get_object_or_404(AnonymousChatSession, session_code=session_code)
    if request.user not in (session.participant1, session.participant2) or not session.participant2_id:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized'}, status=403)
    if session.status != 'active':
        return JsonResponse({'status': 'error', 'message': 'Session is not active.'}, status=409)

    participant1 = request.user == session.participant1
    own_field = 'participant1_public_key' if participant1 else 'participant2_public_key'
    peer_field = 'participant2_public_key' if participant1 else 'participant1_public_key'
    if request.method == 'GET':
        return JsonResponse({
            'own_public_key': getattr(session, own_field),
            'peer_public_key': getattr(session, peer_field),
        })

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON payload.'}, status=400)
    public_key = data.get('public_key') if isinstance(data, dict) else None
    if not isinstance(public_key, str) or len(public_key) > 128:
        return JsonResponse({'status': 'error', 'message': 'Invalid encryption public key.'}, status=400)
    try:
        decoded_key = base64.b64decode(public_key, validate=True)
    except (binascii.Error, ValueError):
        return JsonResponse({'status': 'error', 'message': 'Invalid encryption public key.'}, status=400)
    if len(decoded_key) != 65 or decoded_key[0] != 4:
        return JsonResponse({'status': 'error', 'message': 'Invalid encryption public key.'}, status=400)

    with transaction.atomic():
        session = AnonymousChatSession.objects.select_for_update().get(pk=session.pk)
        current_public_key = getattr(session, own_field)
        if current_public_key and current_public_key != public_key:
            return JsonResponse({
                'status': 'error',
                'message': 'This chat encryption key is already set for another browser session. Start a new chat to continue securely.',
            }, status=409)
        if not current_public_key:
            setattr(session, own_field, public_key)
            session.save(update_fields=[own_field])

    return JsonResponse({
        'status': 'ok',
        'own_public_key': getattr(session, own_field),
        'peer_public_key': getattr(session, peer_field),
    })


@login_required
@require_POST
@never_cache
def send_anon_message_api(request, session_code):
    """Store an encrypted message envelope without receiving message plaintext."""
    session = get_object_or_404(AnonymousChatSession, session_code=session_code)
    
    # Strict privacy verification: only the two assigned peers can communicate
    if request.user != session.participant1 and request.user != session.participant2:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized'}, status=403)
        
    if session.status != 'active':
        return JsonResponse({'status': 'error', 'message': 'Session is not active yet or has ended'}, status=400)
    if _expire_inactive_anon_session(session):
        return JsonResponse({'status': 'error', 'message': 'This chat expired after inactivity.'}, status=400)
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON payload.'}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({'status': 'error', 'message': 'Expected a JSON object.'}, status=400)
    if not session.participant1_public_key or not session.participant2_public_key:
        return JsonResponse({'status': 'error', 'message': 'Secure chat setup is not complete yet.'}, status=409)
    ciphertext = data.get('ciphertext')
    if not isinstance(ciphertext, str) or not ciphertext or len(ciphertext) > 8192:
        return JsonResponse({'status': 'error', 'message': 'Encrypted message is missing or too long.'}, status=400)
    try:
        envelope = json.loads(ciphertext)
        iv = base64.b64decode(envelope['iv'], validate=True)
        encrypted_bytes = base64.b64decode(envelope['ciphertext'], validate=True)
    except (KeyError, TypeError, ValueError, binascii.Error, json.JSONDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid encrypted message.'}, status=400)
    if (
        not isinstance(envelope, dict)
        or envelope.get('version') != 1
        or len(iv) != 12
        or len(encrypted_bytes) < 16
        or len(encrypted_bytes) > 4112
    ):
        return JsonResponse({'status': 'error', 'message': 'Invalid encrypted message.'}, status=400)

    msg = AnonymousMessage.objects.create(
        session=session,
        user=request.user,
        message_ciphertext=ciphertext,
        is_anonymous=True,
    )
    session.last_activity_at = timezone.now()
    if request.user == session.participant1:
        session.participant1_typing_at = None
        session.save(update_fields=['last_activity_at', 'participant1_typing_at'])
    else:
        session.participant2_typing_at = None
        session.save(update_fields=['last_activity_at', 'participant2_typing_at'])
    return JsonResponse({
        'status': 'ok',
        'message': {
            'id': msg.id,
            'is_mine': True,
            'time': msg.created_at.strftime('%I:%M %p'),
        },
    })


@login_required
@require_POST
@never_cache
def typing_anon_chat_api(request, session_code):
    """Update typing heartbeat for the current anonymous chat participant."""
    session = get_object_or_404(AnonymousChatSession, session_code=session_code)
    if request.user != session.participant1 and request.user != session.participant2:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized'}, status=403)
    if session.status != 'active':
        return JsonResponse({'status': 'ok', 'is_typing': False})
    if _expire_inactive_anon_session(session):
        return JsonResponse({'status': 'ok', 'is_typing': False})

    try:
        data = json.loads(request.body or '{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON payload.'}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({'status': 'error', 'message': 'Expected a JSON object.'}, status=400)
    is_typing = bool(data.get('is_typing', True))
    now_ts = timezone.now() if is_typing else None

    if request.user == session.participant1:
        session.participant1_typing_at = now_ts
        session.last_activity_at = timezone.now()
        session.save(update_fields=['participant1_typing_at', 'last_activity_at'])
    else:
        session.participant2_typing_at = now_ts
        session.last_activity_at = timezone.now()
        session.save(update_fields=['participant2_typing_at', 'last_activity_at'])

    return JsonResponse({'status': 'ok', 'is_typing': is_typing})


@login_required
@never_cache
def poll_anon_messages_api(request, session_code):
    """Return encrypted messages, peer activity, and the peer's public key."""
    try:
        session = AnonymousChatSession.objects.get(session_code=session_code)
    except AnonymousChatSession.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Session not found'}, status=404)

    # Privacy verification: only participants are permitted to poll
    if request.user != session.participant1 and request.user != session.participant2:
        return JsonResponse({'status': 'error', 'message': 'Access denied'}, status=403)

    if _expire_inactive_anon_session(session):
        return JsonResponse({
            'status': 'ok',
            'messages': [],
            'session_status': 'ended',
            'has_peer': False,
            'last_id': 0,
        })

    if session.status == 'ended':
        return JsonResponse({
            'status': 'ok',
            'messages': [],
            'session_status': 'ended',
            'has_peer': False,
            'last_id': 0,
        })

    since_id = request.GET.get('since', 0)
    try:
        since_id = int(since_id)
    except (ValueError, TypeError):
        since_id = 0

    msgs_qs = (
        session.messages.filter(id__gt=since_id).order_by('created_at')
        if since_id else
        session.messages.order_by('created_at')
    )

    out = [
        {
            'id': m.id,
            'is_mine': m.user == request.user,
            'ciphertext': m.message_ciphertext,
            'time': m.created_at.strftime('%I:%M %p')
        }
        for m in msgs_qs
    ]

    peer_typing_at = (
        session.participant2_typing_at
        if request.user == session.participant1
        else session.participant1_typing_at
    )
    peer_typing = bool(
        peer_typing_at and (timezone.now() - peer_typing_at).total_seconds() <= 5
    )

    return JsonResponse({
        'status': 'ok',
        'messages': out,
        'session_status': session.status,
        'has_peer': session.participant2 is not None,
        'peer_typing': peer_typing,
        'peer_public_key': (
            session.participant2_public_key
            if request.user == session.participant1
            else session.participant1_public_key
        ),
        'last_id': out[-1]['id'] if out else since_id,
    })


@login_required
def ai_chat_view(request):
    return render(request, 'community/ai_chat.html', {'active_nav': 'ai_chat'})
