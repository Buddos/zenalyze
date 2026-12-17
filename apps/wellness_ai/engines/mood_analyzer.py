from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
import math
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils import timezone

from apps.wellness.models import MoodEntry


_MOOD_FIELDS = (
    'created_at',
    'mood_score',
    'primary_emotion',
    'secondary_emotion',
)


def _validated_date(value: date | None, field_name: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f'{field_name} must be a date.')
    return value


def _valid_score(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or not 1 <= value <= 10:
        return None
    return float(value)


def _local_date(value: Any) -> date | None:
    if not isinstance(value, datetime):
        return None
    if timezone.is_aware(value):
        return timezone.localtime(value).date()
    return value.date()


def _average(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def _percentage_change(current: float | None, previous: float | None) -> float | None:
    if current is None or previous in (None, 0):
        return None
    return round(((current - previous) / previous) * 100, 2)


def _emotion_counts(rows: list[dict[str, Any]]) -> Counter:
    counts = Counter()
    for row in rows:
        for field in ('primary_emotion', 'secondary_emotion'):
            emotion = row.get(field)
            if isinstance(emotion, str) and emotion.strip():
                counts[emotion.strip().casefold()] += 1
    return counts


def _period_summary(
    rows: list[dict[str, Any]],
    period_start: date,
    period_end: date,
    label: str,
) -> dict[str, Any]:
    scores = [
        score
        for row in rows
        if (score := _valid_score(row.get('mood_score'))) is not None
    ]
    return {
        'label': label,
        'period_start': period_start.isoformat(),
        'period_end': period_end.isoformat(),
        'record_count': len(rows),
        'valid_score_count': len(scores),
        'average_mood': _average(scores),
    }


def _trend(daily_scores: dict[date, list[float]], threshold: float) -> tuple[str, float | None]:
    points = [
        (day, average)
        for day, scores in sorted(daily_scores.items())
        if (average := _average(scores)) is not None
    ]
    if len(points) < 3:
        return 'insufficient_data', None

    origin = points[0][0]
    x_values = [(day - origin).days for day, _ in points]
    y_values = [value for _, value in points]
    x_mean = sum(x_values) / len(x_values)
    y_mean = sum(y_values) / len(y_values)
    denominator = sum((x - x_mean) ** 2 for x in x_values)
    if not denominator:
        return 'insufficient_data', None

    slope = sum(
        (x - x_mean) * (y - y_mean)
        for x, y in zip(x_values, y_values)
    ) / denominator
    slope = round(slope, 4)
    if slope >= threshold:
        direction = 'increasing'
    elif slope <= -threshold:
        direction = 'decreasing'
    else:
        direction = 'stable'
    return direction, slope


def _build_analysis(
    rows: list[dict[str, Any]],
    previous_rows: list[dict[str, Any]],
    start_date: date,
    end_date: date,
    trend_threshold: float,
) -> dict[str, Any]:
    scores = [
        score
        for row in rows
        if (score := _valid_score(row.get('mood_score'))) is not None
    ]
    previous_scores = [
        score
        for row in previous_rows
        if (score := _valid_score(row.get('mood_score'))) is not None
    ]
    average_mood = _average(scores)
    previous_average = _average(previous_scores)
    difference = (
        round(average_mood - previous_average, 2)
        if average_mood is not None and previous_average is not None
        else None
    )

    daily_rows: dict[date, list[dict[str, Any]]] = defaultdict(list)
    daily_scores: dict[date, list[float]] = defaultdict(list)
    current_emotions = _emotion_counts(rows)
    previous_emotions = _emotion_counts(previous_rows)

    for row in rows:
        entry_date = _local_date(row.get('created_at'))
        if entry_date is None or not start_date <= entry_date <= end_date:
            continue
        daily_rows[entry_date].append(row)
        score = _valid_score(row.get('mood_score'))
        if score is not None:
            daily_scores[entry_date].append(score)

    daily_summaries = [
        _period_summary(daily_rows[day], day, day, day.isoformat())
        for day in sorted(daily_rows)
    ]

    weekly_rows: dict[date, list[dict[str, Any]]] = defaultdict(list)
    monthly_rows: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for day, day_rows in daily_rows.items():
        week_start = day - timedelta(days=day.weekday())
        month_start = day.replace(day=1)
        weekly_rows[week_start].extend(day_rows)
        monthly_rows[month_start].extend(day_rows)

    weekly_summaries = []
    for week_start, week_records in sorted(weekly_rows.items()):
        visible_start = max(start_date, week_start)
        visible_end = min(end_date, week_start + timedelta(days=6))
        weekly_summaries.append(_period_summary(
            week_records,
            visible_start,
            visible_end,
            f'Week of {visible_start.isoformat()}',
        ))

    monthly_summaries = []
    for month_start, month_records in sorted(monthly_rows.items()):
        next_month = (
            month_start.replace(year=month_start.year + 1, month=1)
            if month_start.month == 12
            else month_start.replace(month=month_start.month + 1)
        )
        visible_start = max(start_date, month_start)
        visible_end = min(end_date, next_month - timedelta(days=1))
        monthly_summaries.append(_period_summary(
            month_records,
            visible_start,
            visible_end,
            month_start.strftime('%Y-%m'),
        ))

    high_low_periods = {}
    for name, summaries in (
        ('daily', daily_summaries),
        ('weekly', weekly_summaries),
        ('monthly', monthly_summaries),
    ):
        scored_periods = [item for item in summaries if item['average_mood'] is not None]
        high_low_periods[name] = {
            'highest': max(scored_periods, key=lambda item: item['average_mood'], default=None),
            'lowest': min(scored_periods, key=lambda item: item['average_mood'], default=None),
        }

    trend_direction, trend_slope = _trend(daily_scores, trend_threshold)
    distinct_days = len(daily_scores)
    if not scores:
        sufficiency_level = 'insufficient'
    elif distinct_days < 3:
        sufficiency_level = 'limited'
    elif len(scores) < 7:
        sufficiency_level = 'developing'
    else:
        sufficiency_level = 'adequate'

    emotional_state_changes = []
    for emotion in sorted(set(current_emotions) | set(previous_emotions)):
        previous_count = previous_emotions[emotion] if previous_rows else None
        current_count = current_emotions[emotion]
        emotional_state_changes.append({
            'emotion': emotion,
            'current_count': current_count,
            'previous_count': previous_count,
            'change': current_count - previous_count if previous_count is not None else None,
        })

    observations = []
    if average_mood is not None and previous_average is not None:
        if difference > 0:
            direction_text = 'higher'
        elif difference < 0:
            direction_text = 'lower'
        else:
            direction_text = 'unchanged'
        observations.append({
            'type': 'period_comparison',
            'text': (
                f'Average recorded mood was {abs(difference):g} points '
                f'{direction_text} than in the previous period.'
            ),
        })
    if trend_direction in ('increasing', 'decreasing'):
        trend_word = 'upward' if trend_direction == 'increasing' else 'downward'
        observations.append({
            'type': 'recorded_trend',
            'text': (
                f'Recorded daily mood averages are trending {trend_word} '
                f'by {abs(trend_slope):g} points per day.'
            ),
        })
    if not scores and rows:
        observations.append({
            'type': 'missing_scores',
            'text': 'Records exist in this period, but none contain a usable mood score.',
        })

    return {
        'period': {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
            'days': (end_date - start_date).days + 1,
        },
        'record_count': len(rows),
        'valid_score_count': len(scores),
        'average_mood': average_mood,
        'previous_period_average': previous_average,
        'period_comparison': {
            'record_count': len(previous_rows),
            'average_mood': previous_average,
            'difference': difference,
            'percentage_change': _percentage_change(average_mood, previous_average),
        },
        'daily_summaries': daily_summaries,
        'weekly_summaries': weekly_summaries,
        'monthly_summaries': monthly_summaries,
        'high_low_periods': high_low_periods,
        'trend_direction': trend_direction,
        'trend_slope_points_per_day': trend_slope,
        'emotion_counts': dict(sorted(current_emotions.items())),
        'emotional_state_changes': emotional_state_changes,
        'observations': observations,
        'data_sufficiency': {
            'level': sufficiency_level,
            'valid_score_count': len(scores),
            'distinct_days_with_scores': distinct_days,
            'minimum_days_for_trend': 3,
        },
        'limitations': [
            'This analysis reflects only the mood records entered by the user for these dates.',
            'Mood scores and emotion labels are self-reported and do not establish a mental health condition.',
            'Trend direction is not calculated unless there are at least three distinct days with valid scores.',
            'Percentage change is omitted when the previous average is zero or unavailable.',
        ],
    }


def analyze_mood(
    user: AbstractBaseUser,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    trend_threshold: float = 0.1,
) -> dict[str, Any]:
    """Return descriptive mood summaries scoped to one authenticated user."""
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for mood analysis.')
    start_date = _validated_date(start_date, 'start_date')
    end_date = _validated_date(end_date, 'end_date')
    if isinstance(trend_threshold, bool) or not isinstance(trend_threshold, (int, float)):
        raise ValueError('trend_threshold must be a non-negative number.')
    if not math.isfinite(trend_threshold) or trend_threshold < 0:
        raise ValueError('trend_threshold must be a non-negative number.')

    end_date = end_date or timezone.localdate()
    start_date = start_date or end_date - timedelta(days=29)
    if start_date > end_date:
        raise ValueError('start_date must be on or before end_date.')

    period_days = (end_date - start_date).days + 1
    previous_end = start_date - timedelta(days=1)
    previous_start = previous_end - timedelta(days=period_days - 1)

    def get_rows(range_start: date, range_end: date) -> list[dict[str, Any]]:
        return list(
            MoodEntry.objects.filter(
                user=user,
                created_at__date__range=(range_start, range_end),
            ).values(*_MOOD_FIELDS)
        )

    current_rows = get_rows(start_date, end_date)
    previous_rows = get_rows(previous_start, previous_end)
    return _build_analysis(
        current_rows,
        previous_rows,
        start_date,
        end_date,
        float(trend_threshold),
    )
