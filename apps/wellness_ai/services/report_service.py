from datetime import date, datetime
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.db.models import Avg, Count, Sum

from apps.wellness.models import MoodEntry, UserExerciseSession
from .goal_progress_service import get_goal_progress_summary
from .insight_service import generate_personalized_insights


_REPORT_SOURCES = {
    'comprehensive': {'mood', 'stress', 'emotions', 'lifestyle'},
    'mood': {'mood', 'emotions'},
    'stress_sleep': {'stress', 'lifestyle'},
}


def build_wellness_report(
    user: AbstractBaseUser,
    *,
    start_date: date,
    end_date: date,
    report_type: str = 'comprehensive',
) -> dict[str, Any]:
    """Build a private, content-free report from a user's structured records."""
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for wellness reports.')
    for value, name in ((start_date, 'start_date'), (end_date, 'end_date')):
        if not isinstance(value, date) or isinstance(value, datetime):
            raise ValueError(f'{name} must be a date.')
    if start_date > end_date:
        raise ValueError('start_date must be on or before end_date.')
    if report_type not in _REPORT_SOURCES:
        raise ValueError('report_type must be comprehensive, mood, or stress_sleep.')

    mood_records = MoodEntry.objects.filter(
        user=user,
        created_at__date__range=(start_date, end_date),
    )
    mood_stats = mood_records.aggregate(
        check_in_count=Count('pk'),
        average_mood=Avg('mood_score'),
        average_stress=Avg('stress_level'),
        average_sleep=Avg('sleep_quality'),
        average_energy=Avg('energy_level'),
    )
    exercise_stats = UserExerciseSession.objects.filter(
        user=user,
        completed=True,
        started_at__date__range=(start_date, end_date),
    ).aggregate(
        completed_practice_count=Count('pk'),
        completed_practice_minutes=Sum('duration_minutes'),
    )
    insights = generate_personalized_insights(
        user,
        start_date=start_date,
        end_date=end_date,
    )
    included_sources = _REPORT_SOURCES[report_type]
    included_insights = [
        item for item in insights['insights']
        if item['source'] in included_sources
    ]
    goal_progress = get_goal_progress_summary(
        user,
        start_date=start_date,
        end_date=end_date,
    )

    return {
        'report_type': report_type,
        'period': {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
            'days': (end_date - start_date).days + 1,
        },
        'metrics': {
            key: (round(value, 1) if value is not None else None)
            for key, value in mood_stats.items()
        },
        'activities': {
            'completed_practice_count': exercise_stats['completed_practice_count'],
            'completed_practice_minutes': exercise_stats['completed_practice_minutes'] or 0,
            'goal_update_count': goal_progress['goal_update_count'],
            'completed_goal_update_count': sum(
                item['completed_goal_state_count']
                for item in goal_progress['progress_history']
            ),
            'current_goal_summary': goal_progress['summary'],
        },
        'insights': included_insights,
        'data_coverage': insights['data_coverage'],
        'limitations': [
            *insights['limitations'],
            'Goal history begins when progress tracking was enabled; earlier changes cannot be reconstructed.',
            'This report is generated for you and is not shared with a counsellor or any other person.',
        ],
    }
