from datetime import date, datetime, timedelta
import hashlib
import json
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.db.models import Count, F, Q
from django.utils import timezone

from apps.administration.models import CrisisResource
from apps.community.models import GroupCounsellingSession
from apps.therapists.models import Therapist
from apps.wellness.models import WellnessGoal
from apps.wellness_ai.services.recommendation_service import (
    get_personalized_recommendations,
)
from apps.wellness_ai.services.support_service import get_professional_support_summary


_JOURNAL_PROMPTS = (
    'What felt supportive or manageable for you recently?',
    'What is one small thing you would like to make space for this week?',
    'What would you say to a friend who described a similar day?',
)


def _validate_date(value: date | None, field_name: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f'{field_name} must be a date.')
    return value


def _candidate(
    recommendation_type: str,
    title: str,
    description: str,
    reason: str,
    evidence: dict[str, Any],
    *,
    href: str,
    activity=None,
    group_session=None,
) -> dict[str, Any]:
    fingerprint_source = json.dumps(
        [recommendation_type, title, evidence.get('metric'), evidence.get('period')],
        sort_keys=True,
    )
    return {
        'fingerprint': hashlib.sha256(fingerprint_source.encode()).hexdigest(),
        'recommendation_type': recommendation_type,
        'title': title,
        'description': description,
        'reason': reason,
        'evidence': evidence,
        'href': href,
        'related_activity': activity,
        'related_group_session': group_session,
    }


def get_wellness_recommendations(
    user: AbstractBaseUser,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    """Return optional, evidence-linked actions using public resources and structured records only."""
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for recommendations.')
    end_date = _validate_date(end_date, 'end_date') or timezone.localdate()
    start_date = _validate_date(start_date, 'start_date') or end_date - timedelta(days=29)
    if start_date > end_date:
        raise ValueError('start_date must be on or before end_date.')

    recommendation_data = get_professional_support_summary(
        user,
        start_date=start_date,
        end_date=end_date,
    )
    support_evidence = recommendation_data['evidence']
    if support_evidence['check_in_count'] < 3:
        return {
            'recommendations': [],
            'period': {
                'start_date': start_date.isoformat(),
                'end_date': end_date.isoformat(),
            },
            'data_sufficiency': {
                'level': 'insufficient',
                'check_in_count': support_evidence['check_in_count'],
                'minimum_check_ins': 3,
            },
            'limitations': [
                'Suggestions are optional and based only on structured wellness records and published platform resources.',
                'They are not treatment advice and do not imply that any activity will cure a condition.',
            ],
        }

    from apps.wellness_ai.engines.mood_analyzer import analyze_mood
    from apps.wellness_ai.engines.stress_analyzer import analyze_stress
    from apps.wellness_ai.engines.lifestyle_analyzer import analyze_lifestyle

    mood = analyze_mood(user, start_date=start_date, end_date=end_date)
    stress = analyze_stress(user, start_date=start_date, end_date=end_date)
    lifestyle = analyze_lifestyle(user, start_date=start_date, end_date=end_date)
    average_mood = mood['average_mood']
    mood_change = mood['period_comparison']['difference']
    average_sleep = lifestyle['ratings']['sleep_quality']['average']
    average_energy = lifestyle['ratings']['energy_level']['average']
    exercises = get_personalized_recommendations(
        user,
        start_date=start_date,
        end_date=end_date,
        check_in_count=support_evidence['check_in_count'],
        mood_average=average_mood,
        stress_average=stress['average_stress'],
        sleep_average=average_sleep,
        energy_average=average_energy,
        mood_change=mood_change,
    )

    period = {
        'start_date': start_date.isoformat(),
        'end_date': end_date.isoformat(),
    }
    candidates = []
    for item in exercises['recommendations']:
        exercise = item['exercise']
        category = (
            'breathing' if exercise.category == 'breathing'
            else 'mindfulness' if exercise.category in ('grounding', 'mindfulness', 'meditation')
            else 'exercise'
        )
        candidates.append(_candidate(
            category,
            exercise.title,
            f'{exercise.duration_minutes} minute {exercise.get_category_display().lower()} practice.',
            item['reason'],
            {
                'period': period,
                'evidence': item['supporting_records']['evidence'],
            },
            href=f'/exercises/?cat={exercise.category}',
            activity=exercise,
        ))

    candidates.extend((
        _candidate(
            'journaling',
            'Try a private reflection prompt',
            _JOURNAL_PROMPTS[(support_evidence['check_in_count'] - 3) % len(_JOURNAL_PROMPTS)],
            'A private reflection is available if writing feels useful; journal content is not analyzed.',
            {
                'metric': 'structured_check_ins',
                'value': support_evidence['check_in_count'],
                'period': period,
            },
            href='/journal/',
        ),
        _candidate(
            'routine',
            'Choose one small, supportive routine',
            'Consider a manageable pause, regular wind-down, or short walk that suits your circumstances.',
            'A small routine is an optional general wellbeing activity, not a treatment or a prediction.',
            {
                'metric': 'structured_check_ins',
                'value': support_evidence['check_in_count'],
                'period': period,
            },
            href='/analytics/',
        ),
        _candidate(
            'goal',
            'Set or review a personal wellness goal',
            'Choose a small goal that matters to you and adjust it whenever your needs change.',
            'Your wellness goals are private and remain under your control.',
            {
                'metric': 'structured_check_ins',
                'value': support_evidence['check_in_count'],
                'period': period,
            },
            href='/goals/',
        ),
    ))

    support_level = recommendation_data['level']
    if support_level == 'support_suggested':
        candidates.append(_candidate(
            'counsellor',
            'Explore verified counsellors',
            'View available counsellor profiles and decide for yourself whether to reach out.',
            recommendation_data['message'],
            {
                'metric': 'recorded_support_pattern',
                'value': support_evidence,
                'period': period,
            },
            href='/therapists/',
        ))
        now = timezone.now()
        group_sessions = GroupCounsellingSession.objects.filter(
            status='scheduled',
            starts_at__gt=now,
            facilitator__is_verified=True,
            facilitator__is_active=True,
            facilitator__user__is_active=True,
            facilitator__user__role='therapist',
        ).filter(
            Q(registration_deadline__isnull=True)
            | Q(registration_deadline__gt=now)
        ).annotate(
            registered_participant_count=Count(
                'registrations',
                filter=Q(registrations__status__in=('registered', 'attended')),
                distinct=True,
            ),
        ).filter(
            registered_participant_count__lt=F('capacity'),
        ).select_related(
            'facilitator',
        ).order_by('starts_at')[:2]
        for session in group_sessions:
            candidates.append(_candidate(
                'group_counselling',
                session.title,
                f'{session.get_category_display()} · {timezone.localtime(session.starts_at).strftime("%b %d, %Y %H:%M")}',
                'An upcoming group support option is available. Participation is your choice.',
                {
                    'metric': 'upcoming_published_group_session',
                    'period': period,
                },
                href=f'/group-counselling/{session.pk}/',
                group_session=session,
            ))

    if support_level in ('monitor', 'support_suggested'):
        resource = CrisisResource.objects.filter(is_active=True).order_by('-priority').first()
        if resource:
            candidates.append(_candidate(
                'resource',
                resource.resource_name,
                resource.description or 'View this support resource and its contact details.',
                'A platform-listed support resource is available if you choose to use it.',
                {
                    'metric': 'published_support_resource',
                    'period': period,
                },
                href='/crisis-help/',
            ))

    available_counsellors = Therapist.objects.filter(
        is_active=True,
        is_verified=True,
        user__is_active=True,
        user__role='therapist',
    ).count()
    if support_level == 'support_suggested' and not available_counsellors:
        candidates = [
            item for item in candidates
            if item['recommendation_type'] != 'counsellor'
        ]

    return {
        'recommendations': candidates[:8],
        'period': period,
        'data_sufficiency': {
            'level': (
                'developing'
                if support_evidence['check_in_count'] < 7
                else 'adequate'
            ),
            'check_in_count': support_evidence['check_in_count'],
            'minimum_check_ins': 3,
        },
        'limitations': [
            'Suggestions are optional and based only on structured wellness records and published platform resources.',
            'Journal text, peer chats, counselling notes, and private messages are not read or sent to external services.',
            'Suggestions are not treatment advice and do not imply that an activity will cure a condition.',
            'The system does not book appointments or share your wellness records with counsellors.',
        ],
    }
