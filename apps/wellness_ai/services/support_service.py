from datetime import date, datetime, timedelta
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils import timezone

from apps.administration.models import CrisisResource
from apps.therapists.models import Therapist
from apps.wellness.models import MoodEntry


def _validated_date(value: date | None, field_name: str) -> date | None:
    if value is None:
        return value
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f'{field_name} must be a date.')
    return value


def get_professional_support_summary(
    user: AbstractBaseUser,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    immediate_safety_concern: bool = False,
) -> dict[str, Any]:
    """Provide cautious support routing using structured check-ins and user-confirmed need."""
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for support guidance.')

    today = timezone.localdate()
    start_date = _validated_date(start_date, 'start_date')
    end_date = _validated_date(end_date, 'end_date')
    end_date = end_date or today
    start_date = start_date or end_date - timedelta(days=29)
    if start_date > end_date:
        raise ValueError('start_date must be on or before end_date.')

    entries = list(
        MoodEntry.objects.filter(
            user=user,
            created_at__date__range=(start_date, end_date),
        ).values('mood_score', 'stress_level', 'created_at')
    )

    elevated_stress_count = sum(
        entry['stress_level'] is not None and entry['stress_level'] >= 7
        for entry in entries
    )
    low_mood_count = sum(
        entry['mood_score'] is not None and entry['mood_score'] <= 4
        for entry in entries
    )

    latest_entry = (
        MoodEntry.objects.filter(user=user)
        .order_by('-created_at')
        .values_list('created_at', flat=True)
        .first()
    )
    days_since_check_in = None
    if latest_entry is not None:
        latest_date = (
            timezone.localtime(latest_entry).date()
            if timezone.is_aware(latest_entry)
            else latest_entry.date()
        )
        days_since_check_in = max(0, (today - latest_date).days)

    if immediate_safety_concern:
        level = 'urgent'
        title = 'Immediate support may help'
        message = (
            'You indicated that you may need urgent support. Reaching a trusted person '
            'or local emergency service now is important.'
        )
        next_step = 'Use the urgent resources below and contact a trusted person.'
    elif len(entries) >= 3 and elevated_stress_count >= 3 and low_mood_count >= 3:
        level = 'support_suggested'
        title = 'Professional support suggested'
        message = (
            'Repeated low mood and elevated stress have appeared in several recent check-ins.'
        )
        next_step = 'Consider speaking with a registered counsellor or trusted support person.'
    elif elevated_stress_count >= 3 or (
        len(entries) >= 3
        and low_mood_count >= 3
    ):
        level = 'monitor'
        title = 'Monitor and check in'
        message = (
            'Some repeated mood or stress patterns were recorded during this period.'
        )
        next_step = 'Keep checking in and consider a short self-care practice.'
    elif days_since_check_in is not None and days_since_check_in >= 14:
        level = 'monitor'
        title = 'Gentle check-in reminder'
        message = 'You have not created a mood check-in for more than two weeks.'
        next_step = 'A simple check-in is optional; consider reaching out if you feel unsettled.'
    else:
        level = 'normal'
        title = 'Continue at your pace'
        message = 'No sustained support pattern was identified from the recent structured records.'
        next_step = 'Continue wellness activities and seek support whenever it feels useful.'

    crisis_resources_count = CrisisResource.objects.filter(is_active=True).count()
    counsellor_count = Therapist.objects.filter(
        is_active=True,
        is_verified=True,
        user__is_active=True,
        user__role='therapist',
    ).count()

    return {
        'level': level,
        'title': title,
        'message': message,
        'next_step': next_step,
        'period': {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
        },
        'evidence': {
            'check_in_count': len(entries),
            'elevated_stress_count': elevated_stress_count,
            'low_mood_count': low_mood_count,
            'days_since_check_in': days_since_check_in,
        },
        'available_resources': {
            'crisis_resource_count': crisis_resources_count,
            'verified_counsellor_count': counsellor_count,
        },
        'limitations': [
            'This is a support-routing guide, not a clinical diagnosis.',
            'Mood scores alone do not determine immediate safety.',
            'Urgent status is activated only by an explicit user safety concern.',
        ],
    }
