from datetime import date, datetime, timedelta
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils import timezone

from .emotion_analyzer import analyze_emotions
from .lifestyle_analyzer import analyze_lifestyle
from .mood_analyzer import analyze_mood
from .stress_analyzer import analyze_stress


_METRICS = (
    ('mood', 'mood', 'average_mood', 'higher'),
    ('stress', 'stress', 'average_stress', 'lower'),
    ('sleep_quality', 'lifestyle', 'average_sleep_quality', 'higher'),
    ('energy_level', 'lifestyle', 'average_energy_level', 'higher'),
)


def _validate_date(value: date | None, field_name: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f'{field_name} must be a date.')
    return value


def detect_wellness_trends(
    user: AbstractBaseUser,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    """Compare recorded, structured wellness indicators without inferring diagnoses."""
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for trend detection.')
    end_date = _validate_date(end_date, 'end_date') or timezone.localdate()
    start_date = _validate_date(start_date, 'start_date') or end_date - timedelta(days=29)
    if start_date > end_date:
        raise ValueError('start_date must be on or before end_date.')

    analyses = {
        'mood': analyze_mood(user, start_date=start_date, end_date=end_date),
        'stress': analyze_stress(user, start_date=start_date, end_date=end_date),
        'emotions': analyze_emotions(user, start_date=start_date, end_date=end_date),
        'lifestyle': analyze_lifestyle(user, start_date=start_date, end_date=end_date),
    }
    trends = []
    for metric, source, field, favorable_direction in _METRICS:
        analysis = analyses[source]
        if source == 'mood':
            current = analysis['average_mood']
            previous = analysis['previous_period_average']
            direction = analysis['trend_direction']
            record_count = analysis['valid_score_count']
            distinct_days = analysis['data_sufficiency']['distinct_days_with_scores']
        elif source == 'stress':
            current = analysis['average_stress']
            previous = analysis['previous_period_average']
            direction = analysis['trend_direction']
            record_count = analysis['valid_stress_count']
            distinct_days = analysis['data_sufficiency']['distinct_days_with_stress']
        else:
            rating = 'sleep_quality' if metric == 'sleep_quality' else 'energy_level'
            rating_data = analysis['ratings'][rating]
            comparison = analysis['period_comparison'][rating]
            current = rating_data['average']
            previous = comparison['previous_average']
            direction = analysis['trends'][rating]['direction']
            record_count = rating_data['record_count']
            distinct_days = sum(
                item['ratings'][rating]['record_count'] > 0
                for item in analysis['daily_summaries']
            )

        difference = (
            round(current - previous, 2)
            if current is not None and previous is not None
            else None
        )
        if record_count == 0:
            status = 'no_records'
        elif distinct_days < 3:
            status = 'insufficient_data'
        elif difference is None:
            status = 'building_baseline'
        elif abs(difference) < 0.5 or direction == 'stable':
            status = 'stable'
        elif (difference > 0) == (favorable_direction == 'higher'):
            status = 'improving'
        else:
            status = 'declining'

        trends.append({
            'metric': metric,
            'current_average': current,
            'previous_period_average': previous,
            'difference': difference,
            'direction': direction,
            'status': status,
            'supporting_records': record_count,
            'distinct_days': distinct_days,
            'evidence': (
                f'{record_count} recorded ratings across {distinct_days} distinct days'
                if record_count
                else 'No ratings were recorded in this period.'
            ),
        })

    period_days = (end_date - start_date).days + 1
    current_check_in_days = {
        date.fromisoformat(item['label'])
        for item in analyses['mood']['daily_summaries']
    }
    gaps = []
    gap_start = None
    for offset in range(period_days):
        day = start_date + timedelta(days=offset)
        if day not in current_check_in_days:
            if gap_start is None:
                gap_start = day
        elif gap_start is not None:
            gaps.append({
                'start_date': gap_start.isoformat(),
                'end_date': (day - timedelta(days=1)).isoformat(),
                'days': (day - gap_start).days,
            })
            gap_start = None
    if gap_start is not None:
        gaps.append({
            'start_date': gap_start.isoformat(),
            'end_date': end_date.isoformat(),
            'days': (end_date - gap_start).days + 1,
        })

    return {
        'period': {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
            'days': period_days,
        },
        'trends': trends,
        'emotion_patterns': analyses['emotions']['most_frequent_emotions'],
        'activity_consistency': analyses['lifestyle']['activity'],
        'missing_check_in_periods': gaps,
        'data_sufficiency': {
            'level': (
                'insufficient'
                if not any(item['supporting_records'] for item in trends)
                else 'limited'
                if not any(item['distinct_days'] >= 3 for item in trends)
                else 'developing'
            ),
            'minimum_distinct_days_for_comparison': 3,
        },
        'limitations': [
            'Only records explicitly entered by the signed-in user are included.',
            'Missing check-ins are shown as gaps and are not treated as negative outcomes.',
            'Period comparisons describe associations and do not establish cause or diagnosis.',
            'Three distinct days are required before a period comparison is described as a trend.',
        ],
    }
