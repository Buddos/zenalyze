from collections import defaultdict
from datetime import date, datetime, timedelta
import math
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils import timezone

from apps.wellness.models import MoodEntry, UserExerciseSession
from .stress_analyzer import _correlation, _local_date, _trend, _valid_rating


_LIFESTYLE_FIELDS = (
    'created_at',
    'mood_score',
    'stress_level',
    'sleep_quality',
    'energy_level',
)
_RATING_LIMITS = {
    'mood_score': 10,
    'stress_level': 10,
    'sleep_quality': 5,
    'energy_level': 10,
}


def _validated_date(value: date | None, field_name: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f'{field_name} must be a date.')
    return value


def _average(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def _rating_summary(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    summary = {}
    for field, maximum in _RATING_LIMITS.items():
        values = [
            value
            for row in rows
            if (value := _valid_rating(row.get(field), maximum)) is not None
        ]
        summary[field] = {
            'average': _average(values),
            'record_count': len(values),
        }
    return summary


def _activity_summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    completed = [row for row in rows if row.get('completed') is True]
    valid_durations = [
        duration
        for row in completed
        if isinstance(duration := row.get('duration_minutes'), int)
        and not isinstance(duration, bool)
        and duration >= 0
    ]
    return {
        'session_count': len(rows),
        'completed_session_count': len(completed),
        'completed_duration_minutes': sum(valid_durations),
        'duration_record_count': len(valid_durations),
    }


def _period_summary(
    rows: list[dict[str, Any]],
    activity_rows: list[dict[str, Any]],
    period_start: date,
    period_end: date,
    label: str,
) -> dict[str, Any]:
    return {
        'label': label,
        'period_start': period_start.isoformat(),
        'period_end': period_end.isoformat(),
        'record_count': len(rows),
        'ratings': _rating_summary(rows),
        'activity': _activity_summary(activity_rows),
    }


def _activity_day_comparison(
    rows_by_day: dict[date, list[dict[str, Any]]],
    activity_by_day: dict[date, list[dict[str, Any]]],
) -> dict[str, Any]:
    metric_fields = ('mood_score', 'stress_level', 'sleep_quality', 'energy_level')
    groups: dict[str, dict[str, Any]] = {
        'with_completed_activity': {
            'day_count': 0,
            'check_in_count': 0,
            'daily_averages': defaultdict(list),
        },
        'without_completed_activity': {
            'day_count': 0,
            'check_in_count': 0,
            'daily_averages': defaultdict(list),
        },
    }

    for day, day_rows in rows_by_day.items():
        has_completed_activity = any(
            row.get('completed') is True
            for row in activity_by_day.get(day, [])
        )
        group_name = (
            'with_completed_activity'
            if has_completed_activity
            else 'without_completed_activity'
        )
        group = groups[group_name]
        group['day_count'] += 1
        group['check_in_count'] += len(day_rows)
        for field in metric_fields:
            maximum = _RATING_LIMITS[field]
            values = [
                value
                for row in day_rows
                if (value := _valid_rating(row.get(field), maximum)) is not None
            ]
            average = _average(values)
            if average is not None:
                group['daily_averages'][field].append(average)

    result = {}
    for group_name, group in groups.items():
        result[group_name] = {
            'day_count': group['day_count'],
            'check_in_count': group['check_in_count'],
            'daily_average_ratings': {
                field: _average(group['daily_averages'].get(field, []))
                for field in _RATING_LIMITS
            },
        }
    result['minimum_days_per_group_for_observation'] = 3
    result['differences_with_activity_minus_without'] = {}
    active = result['with_completed_activity']
    inactive = result['without_completed_activity']
    enough_days = (
        active['day_count'] >= 3
        and inactive['day_count'] >= 3
    )
    result['sufficient_days_for_observation'] = enough_days
    if enough_days:
        for field in metric_fields:
            active_average = active['daily_average_ratings'].get(field)
            inactive_average = inactive['daily_average_ratings'].get(field)
            if active_average is not None and inactive_average is not None:
                result['differences_with_activity_minus_without'][field] = round(
                    active_average - inactive_average,
                    2,
                )
    return result


def _build_analysis(
    rows: list[dict[str, Any]],
    previous_rows: list[dict[str, Any]],
    activity_rows: list[dict[str, Any]],
    previous_activity_rows: list[dict[str, Any]],
    start_date: date,
    end_date: date,
    trend_threshold: float,
    minimum_association_samples: int,
) -> dict[str, Any]:
    rows_by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
    activity_by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        entry_date = _local_date(row.get('created_at'))
        if entry_date is not None and start_date <= entry_date <= end_date:
            rows_by_day[entry_date].append(row)
    for row in activity_rows:
        activity_date = _local_date(row.get('started_at'))
        if activity_date is not None and start_date <= activity_date <= end_date:
            activity_by_day[activity_date].append(row)

    current_rows = [
        row for day_rows in rows_by_day.values() for row in day_rows
    ]
    current_activity_rows = [
        row for day_rows in activity_by_day.values() for row in day_rows
    ]
    current_ratings = _rating_summary(current_rows)
    previous_ratings = _rating_summary(previous_rows)
    period_comparison = {}
    for field in _RATING_LIMITS:
        current_average = current_ratings[field]['average']
        previous_average = previous_ratings[field]['average']
        period_comparison[field] = {
            'current_average': current_average,
            'current_record_count': current_ratings[field]['record_count'],
            'previous_average': previous_average,
            'previous_record_count': previous_ratings[field]['record_count'],
            'difference': (
                round(current_average - previous_average, 2)
                if current_average is not None and previous_average is not None
                else None
            ),
        }

    period_days = set(rows_by_day) | set(activity_by_day)
    daily_summaries = [
        _period_summary(
            rows_by_day.get(day, []),
            activity_by_day.get(day, []),
            day,
            day,
            day.isoformat(),
        )
        for day in sorted(period_days)
    ]

    weekly_rows: dict[date, list[dict[str, Any]]] = defaultdict(list)
    weekly_activity: dict[date, list[dict[str, Any]]] = defaultdict(list)
    monthly_rows: dict[date, list[dict[str, Any]]] = defaultdict(list)
    monthly_activity: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for day in period_days:
        day_rows = rows_by_day.get(day, [])
        week_start = day - timedelta(days=day.weekday())
        month_start = day.replace(day=1)
        weekly_rows[week_start].extend(day_rows)
        weekly_activity[week_start].extend(activity_by_day.get(day, []))
        monthly_rows[month_start].extend(day_rows)
        monthly_activity[month_start].extend(activity_by_day.get(day, []))

    weekly_summaries = []
    for week_start, period_rows in sorted(weekly_rows.items()):
        visible_start = max(start_date, week_start)
        visible_end = min(end_date, week_start + timedelta(days=6))
        weekly_summaries.append(_period_summary(
            period_rows,
            weekly_activity[week_start],
            visible_start,
            visible_end,
            f'Week of {visible_start.isoformat()}',
        ))

    monthly_summaries = []
    for month_start, period_rows in sorted(monthly_rows.items()):
        next_month = (
            month_start.replace(year=month_start.year + 1, month=1)
            if month_start.month == 12
            else month_start.replace(month=month_start.month + 1)
        )
        visible_start = max(start_date, month_start)
        visible_end = min(end_date, next_month - timedelta(days=1))
        monthly_summaries.append(_period_summary(
            period_rows,
            monthly_activity[month_start],
            visible_start,
            visible_end,
            month_start.strftime('%Y-%m'),
        ))

    daily_ratings: dict[str, dict[date, list[float]]] = {
        'sleep_quality': defaultdict(list),
        'energy_level': defaultdict(list),
    }
    for day, day_rows in rows_by_day.items():
        for field in daily_ratings:
            maximum = _RATING_LIMITS[field]
            daily_ratings[field][day].extend(
                value
                for row in day_rows
                if (value := _valid_rating(row.get(field), maximum)) is not None
            )
    trends = {}
    for field, scores in daily_ratings.items():
        direction, slope = _trend(scores, trend_threshold)
        trends[field] = {
            'direction': direction,
            'slope_points_per_day': slope,
        }

    associations = {
        'sleep_mood': _correlation(
            current_rows,
            'sleep_quality',
            'mood_score',
            5,
            10,
            minimum_association_samples,
        ),
        'sleep_stress': _correlation(
            current_rows,
            'sleep_quality',
            'stress_level',
            5,
            10,
            minimum_association_samples,
        ),
        'sleep_energy': _correlation(
            current_rows,
            'sleep_quality',
            'energy_level',
            5,
            10,
            minimum_association_samples,
        ),
        'energy_mood': _correlation(
            current_rows,
            'energy_level',
            'mood_score',
            10,
            10,
            minimum_association_samples,
        ),
    }

    high_sleep_mood = []
    low_sleep_mood = []
    for row in current_rows:
        sleep_rating = _valid_rating(row.get('sleep_quality'), 5)
        mood_rating = _valid_rating(row.get('mood_score'), 10)
        if mood_rating is None or sleep_rating is None:
            continue
        if sleep_rating >= 4:
            high_sleep_mood.append(mood_rating)
        elif sleep_rating <= 2:
            low_sleep_mood.append(mood_rating)
    sleep_mood_difference = (
        round(_average(high_sleep_mood) - _average(low_sleep_mood), 2)
        if high_sleep_mood and low_sleep_mood
        else None
    )

    activity_comparison = _activity_day_comparison(
        rows_by_day,
        activity_by_day,
    )
    current_activity_summary = _activity_summary(current_activity_rows)
    previous_activity_summary = _activity_summary(previous_activity_rows)

    observations = []
    for field, result in trends.items():
        if result['direction'] not in ('increasing', 'decreasing'):
            continue
        label = 'Sleep quality' if field == 'sleep_quality' else 'Energy'
        trend_word = 'upward' if result['direction'] == 'increasing' else 'downward'
        observations.append({
            'type': 'recorded_trend',
            'metric': field,
            'text': (
                f'Daily recorded {label.lower()} averages are trending '
                f'{trend_word} by '
                f'{abs(result["slope_points_per_day"]):g} points per day.'
            ),
            'evidence_count': sum(bool(scores) for scores in daily_ratings[field].values()),
        })

    for name, result in associations.items():
        coefficient = result['coefficient']
        if coefficient is None or abs(coefficient) < 0.3:
            continue
        labels = {
            'sleep_mood': ('sleep quality', 'mood'),
            'sleep_stress': ('sleep quality', 'stress'),
            'sleep_energy': ('sleep quality', 'energy'),
            'energy_mood': ('energy', 'mood'),
        }
        first_label, second_label = labels[name]
        direction = 'positive' if coefficient > 0 else 'negative'
        observations.append({
            'type': 'recorded_association',
            'text': (
                f'Recorded {first_label} and {second_label} ratings showed a '
                f'{direction} association (r={coefficient}) across '
                f'{result["sample_size"]} check-ins. This does not show that '
                'one caused the other.'
            ),
            'evidence_count': result['sample_size'],
        })

    if (
        sleep_mood_difference is not None
        and len(high_sleep_mood) >= 2
        and len(low_sleep_mood) >= 2
    ):
        observations.append({
            'type': 'sleep_mood_group_comparison',
            'text': (
                f'Check-ins with sleep ratings of 4 to 5 had an average mood '
                f'{abs(sleep_mood_difference):g} points '
                f'{"higher" if sleep_mood_difference >= 0 else "lower"} than '
                'check-ins with sleep ratings of 1–2. This is an observed '
                'comparison, not evidence of cause.'
            ),
            'evidence_count': len(high_sleep_mood) + len(low_sleep_mood),
            'higher_sleep_check_ins': len(high_sleep_mood),
            'lower_sleep_check_ins': len(low_sleep_mood),
        })

    if activity_comparison['sufficient_days_for_observation']:
        for field, difference in activity_comparison[
            'differences_with_activity_minus_without'
        ].items():
            if difference == 0:
                continue
            label = {
                'mood_score': 'mood',
                'stress_level': 'stress',
                'sleep_quality': 'sleep quality',
                'energy_level': 'energy',
            }[field]
            direction = 'higher' if difference > 0 else 'lower'
            observations.append({
                'type': 'activity_day_comparison',
                'metric': field,
                'text': (
                    f'Average recorded {label} was {abs(difference):g} points '
                    f'{direction} on check-in days with a completed wellness '
                    'session than on days without one. This describes '
                    'co-occurrence, not a cause.'
                ),
                'evidence_count': (
                    activity_comparison['with_completed_activity']['day_count']
                    + activity_comparison['without_completed_activity']['day_count']
                ),
            })

    valid_sleep_count = current_ratings['sleep_quality']['record_count']
    valid_energy_count = current_ratings['energy_level']['record_count']
    if not valid_sleep_count and not valid_energy_count:
        sufficiency_level = 'insufficient'
    elif (
        sum(bool(scores) for scores in daily_ratings['sleep_quality'].values()) < 3
        or sum(bool(scores) for scores in daily_ratings['energy_level'].values()) < 3
    ):
        sufficiency_level = 'limited'
    elif min(valid_sleep_count, valid_energy_count) < minimum_association_samples:
        sufficiency_level = 'developing'
    else:
        sufficiency_level = 'adequate'

    return {
        'period': {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
            'days': (end_date - start_date).days + 1,
        },
        'record_count': len(current_rows),
        'ratings': current_ratings,
        'period_comparison': period_comparison,
        'daily_summaries': daily_summaries,
        'weekly_summaries': weekly_summaries,
        'monthly_summaries': monthly_summaries,
        'trends': trends,
        'associations': associations,
        'sleep_mood_comparison': {
            'higher_sleep_threshold': 4,
            'lower_sleep_threshold': 2,
            'higher_sleep_check_in_count': len(high_sleep_mood),
            'lower_sleep_check_in_count': len(low_sleep_mood),
            'average_mood_difference': sleep_mood_difference,
        },
        'activity': current_activity_summary,
        'previous_period_activity': previous_activity_summary,
        'activity_day_comparison': activity_comparison,
        'data_sufficiency': {
            'level': sufficiency_level,
            'valid_sleep_count': valid_sleep_count,
            'valid_energy_count': valid_energy_count,
            'minimum_days_for_trend': 3,
            'minimum_pairs_for_association': minimum_association_samples,
        },
        'observations': observations,
        'limitations': [
            'Sleep, energy, mood, stress, and activity reflect only records entered by the user for these dates.',
            'Associations and activity-day comparisons describe co-occurrence, not causation.',
            'Correlation is omitted when there are too few paired records or no rating variance.',
            'Sleep quality and energy ratings are self-reported and are not clinical assessments.',
            'Exercise summaries contain counts and duration only; exercise names and journal or trigger text are not included.',
        ],
    }


def analyze_lifestyle(
    user: AbstractBaseUser,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    trend_threshold: float = 0.1,
    minimum_association_samples: int = 5,
) -> dict[str, Any]:
    """Return user-scoped sleep, energy, and wellness activity summaries."""
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for lifestyle analysis.')
    start_date = _validated_date(start_date, 'start_date')
    end_date = _validated_date(end_date, 'end_date')
    if isinstance(trend_threshold, bool) or not isinstance(trend_threshold, (int, float)):
        raise ValueError('trend_threshold must be a non-negative number.')
    if not math.isfinite(trend_threshold) or trend_threshold < 0:
        raise ValueError('trend_threshold must be a non-negative number.')
    if (
        isinstance(minimum_association_samples, bool)
        or not isinstance(minimum_association_samples, int)
        or minimum_association_samples < 3
    ):
        raise ValueError('minimum_association_samples must be an integer of at least 3.')

    end_date = end_date or timezone.localdate()
    start_date = start_date or end_date - timedelta(days=29)
    if start_date > end_date:
        raise ValueError('start_date must be on or before end_date.')

    period_days = (end_date - start_date).days + 1
    previous_end = start_date - timedelta(days=1)
    previous_start = previous_end - timedelta(days=period_days - 1)

    def get_mood_rows(range_start: date, range_end: date) -> list[dict[str, Any]]:
        return list(
            MoodEntry.objects.filter(
                user=user,
                created_at__date__range=(range_start, range_end),
            ).values(*_LIFESTYLE_FIELDS)
        )

    def get_activity_rows(range_start: date, range_end: date) -> list[dict[str, Any]]:
        return list(
            UserExerciseSession.objects.filter(
                user=user,
                started_at__date__range=(range_start, range_end),
            ).values('started_at', 'completed', 'duration_minutes')
        )

    return _build_analysis(
        get_mood_rows(start_date, end_date),
        get_mood_rows(previous_start, previous_end),
        get_activity_rows(start_date, end_date),
        get_activity_rows(previous_start, previous_end),
        start_date,
        end_date,
        float(trend_threshold),
        minimum_association_samples,
    )
