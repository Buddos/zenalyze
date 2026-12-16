from datetime import date, datetime
import math
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser

from apps.wellness.models import Exercise, WellnessRecommendationFeedback


_MINIMUM_CHECK_INS = 3
_MAX_RECOMMENDATIONS = 3
_FOCUS_CATEGORIES = {
    'stress': ('breathing', 'grounding', 'meditation'),
    'sleep': ('breathing', 'meditation', 'mindfulness'),
    'energy': ('yoga_flow', 'yoga', 'grounding'),
    'mood': ('grounding', 'breathing', 'meditation', 'mindfulness'),
}


def _validated_date(value: date, field_name: str) -> date:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f'{field_name} must be a date.')
    return value


def _validated_metric(value: Any, field_name: str, maximum: int) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{field_name} must be a rating from 1 to {maximum}.')
    if not math.isfinite(value) or not 1 <= value <= maximum:
        raise ValueError(f'{field_name} must be a rating from 1 to {maximum}.')
    return float(value)


def _validated_mood_change(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError('mood_change must be a finite number.')
    if not math.isfinite(value):
        raise ValueError('mood_change must be a finite number.')
    return float(value)


def _recommendation_focuses(
    check_in_count: int,
    mood_average: float | None,
    stress_average: float | None,
    sleep_average: float | None,
    energy_average: float | None,
    mood_change: float | None,
) -> list[dict[str, Any]]:
    if check_in_count < _MINIMUM_CHECK_INS:
        return []

    focuses = []
    if stress_average is not None and stress_average >= 7:
        focuses.append({
            'key': 'stress',
            'categories': _FOCUS_CATEGORIES['stress'],
            'reason': (
                f'Your average recorded stress was {stress_average:g}/10 across '
                f'{check_in_count} check-ins. A short guided practice may be '
                'worth trying if it feels helpful.'
            ),
            'evidence': {
                'metric': 'average_stress',
                'value': stress_average,
                'scale': '1-10',
                'record_count': check_in_count,
            },
        })
    if sleep_average is not None and sleep_average <= 2.5:
        focuses.append({
            'key': 'sleep',
            'categories': _FOCUS_CATEGORIES['sleep'],
            'reason': (
                f'Your average recorded sleep quality was {sleep_average:g}/5 '
                f'across {check_in_count} check-ins. You could explore a short '
                'relaxation practice if that suits you.'
            ),
            'evidence': {
                'metric': 'average_sleep_quality',
                'value': sleep_average,
                'scale': '1-5',
                'record_count': check_in_count,
            },
        })
    if energy_average is not None and energy_average <= 4:
        focuses.append({
            'key': 'energy',
            'categories': _FOCUS_CATEGORIES['energy'],
            'reason': (
                f'Your average recorded energy was {energy_average:g}/10 across '
                f'{check_in_count} check-ins. A gentle guided activity may be '
                'an option if it feels comfortable.'
            ),
            'evidence': {
                'metric': 'average_energy',
                'value': energy_average,
                'scale': '1-10',
                'record_count': check_in_count,
            },
        })
    if (
        (mood_average is not None and mood_average <= 4.5)
        or (mood_change is not None and mood_change <= -0.5)
    ):
        reason = (
            f'Your average recorded mood was {mood_average:g}/10 across '
            f'{check_in_count} check-ins.'
            if mood_average is not None and mood_average <= 4.5
            else (
                f'Your average recorded mood was {abs(mood_change):g} points '
                'lower than in the previous period.'
            )
        )
        focuses.append({
            'key': 'mood',
            'categories': _FOCUS_CATEGORIES['mood'],
            'reason': (
                f'{reason} Consider a brief grounding or reflective practice '
                'if it feels useful.'
            ),
            'evidence': {
                'metric': 'average_mood' if mood_average is not None else 'mood_change',
                'value': mood_average if mood_average is not None else mood_change,
                'record_count': check_in_count,
            },
        })
    return focuses


def get_personalized_recommendations(
    user: AbstractBaseUser,
    *,
    start_date: date,
    end_date: date,
    check_in_count: int,
    mood_average: float | None,
    stress_average: float | None,
    sleep_average: float | None,
    energy_average: float | None,
    mood_change: float | None,
) -> dict[str, Any]:
    """Recommend published practices from structured, user-scoped check-in summaries."""
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for recommendations.')
    start_date = _validated_date(start_date, 'start_date')
    end_date = _validated_date(end_date, 'end_date')
    if start_date > end_date:
        raise ValueError('start_date must be on or before end_date.')
    if isinstance(check_in_count, bool) or not isinstance(check_in_count, int) or check_in_count < 0:
        raise ValueError('check_in_count must be a non-negative integer.')

    metrics = {
        'mood_average': _validated_metric(mood_average, 'mood_average', 10),
        'stress_average': _validated_metric(stress_average, 'stress_average', 10),
        'sleep_average': _validated_metric(sleep_average, 'sleep_average', 5),
        'energy_average': _validated_metric(energy_average, 'energy_average', 10),
        'mood_change': _validated_mood_change(mood_change),
    }
    focuses = _recommendation_focuses(
        check_in_count,
        metrics['mood_average'],
        metrics['stress_average'],
        metrics['sleep_average'],
        metrics['energy_average'],
        metrics['mood_change'],
    )
    category_order = []
    for focus in focuses:
        for category in focus['categories']:
            if category not in category_order:
                category_order.append(category)

    exercises = Exercise.objects.filter(
        is_active=True,
        status='published',
        category__in=category_order,
    ).order_by('-is_featured', 'display_order', 'pk')
    feedback = {
        item.exercise_id: item.status
        for item in WellnessRecommendationFeedback.objects.filter(user=user)
    }
    recommendations = []
    for exercise in exercises:
        if exercise.pk in feedback:
            continue
        matching_focuses = [
            focus for focus in focuses
            if exercise.category in focus['categories']
        ]
        if not matching_focuses:
            continue
        recommendations.append({
            'exercise': exercise,
            'reason': matching_focuses[0]['reason'],
            'supporting_records': {
                'period': {
                    'start_date': start_date.isoformat(),
                    'end_date': end_date.isoformat(),
                },
                'evidence': [focus['evidence'] for focus in matching_focuses],
            },
        })
        if len(recommendations) == _MAX_RECOMMENDATIONS:
            break

    history = [
        {
            'exercise': item.exercise,
            'status': item.status,
            'updated_at': item.updated_at,
        }
        for item in WellnessRecommendationFeedback.objects.filter(
            user=user,
        ).select_related('exercise')
    ]
    return {
        'recommendations': recommendations,
        'history': history,
        'feedback_summary': {
            'completed_count': sum(item['status'] == 'completed' for item in history),
            'dismissed_count': sum(item['status'] == 'dismissed' for item in history),
        },
        'period': {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
        },
        'data_sufficiency': {
            'level': (
                'insufficient' if check_in_count < _MINIMUM_CHECK_INS
                else 'developing' if check_in_count < 7
                else 'adequate'
            ),
            'check_in_count': check_in_count,
            'minimum_check_ins': _MINIMUM_CHECK_INS,
        },
        'limitations': [
            'Recommendations are deterministic suggestions based only on structured mood, stress, sleep, and energy summaries.',
            'They are optional, not clinical advice, and do not imply that any factor caused a recorded change.',
            'Only active published practice titles, categories, and durations are returned; journal and trigger text are not read.',
            'Completed or dismissed recommendation status is self-reported by the user.',
        ],
    }
