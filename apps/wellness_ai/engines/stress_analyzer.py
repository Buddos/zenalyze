from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
import math
import re
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils import timezone

from apps.wellness.models import MoodEntry


_STRESS_FIELDS = (
    'created_at',
    'stress_level',
    'mood_score',
    'sleep_quality',
    'energy_level',
    'triggers_factors',
)
_TRIGGER_PATTERNS = {
    'academic pressure': re.compile(
        r'\b(academic|school|university|college|exam|exams|assignment|assignments|'
        r'study|studying|homework|coursework|grades)\b',
        re.IGNORECASE,
    ),
    'financial concerns': re.compile(
        r'\b(finance|finances|financial|money|debt|bill|bills|expense|expenses|rent)\b',
        re.IGNORECASE,
    ),
    'relationship difficulties': re.compile(
        r'\b(relationship|relationships|partner|friend|friends|dating|breakup|'
        r'divorce|marriage)\b',
        re.IGNORECASE,
    ),
    'family challenges': re.compile(
        r'\b(family|families|parent|parents|mother|father|sibling|siblings|'
        r'child|children)\b',
        re.IGNORECASE,
    ),
    'career concerns': re.compile(
        r'\b(work|career|job|workplace|boss|colleague|colleagues|workload|'
        r'unemployment|interview)\b',
        re.IGNORECASE,
    ),
    'loneliness': re.compile(
        r'\b(lonely|loneliness|isolated|isolation|alone)\b',
        re.IGNORECASE,
    ),
    'health-related concerns': re.compile(
        r'\b(health|illness|sick|medical|pain|disease|hospital|diagnosis|surgery)\b',
        re.IGNORECASE,
    ),
}
_OTHER_TRIGGER = 'other user-reported triggers'


def _validate_date(value: date | None, name: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f'{name} must be a date.')
    return value


def _valid_rating(value: Any, maximum: int) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or not 1 <= value <= maximum:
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


def _most_frequent_categories(counts: Counter) -> list[dict[str, Any]]:
    if not counts:
        return []
    highest_count = max(counts.values())
    return [
        {'category': category, 'count': count}
        for category, count in sorted(counts.items())
        if count == highest_count
    ]


def _trigger_categories(value: Any) -> set[str]:
    if not isinstance(value, str) or not value.strip():
        return set()

    categories = set()
    parts = [part.strip() for part in re.split(r'[,;\n]+', value) if part.strip()]
    for part in parts:
        matched = {
            category
            for category, pattern in _TRIGGER_PATTERNS.items()
            if pattern.search(part)
        }
        categories.update(matched or {_OTHER_TRIGGER})
    return categories


def _correlation(
    rows: list[dict[str, Any]],
    first_field: str,
    second_field: str,
    first_max: int,
    second_max: int,
    minimum_pairs: int,
) -> dict[str, Any]:
    pairs = []
    for row in rows:
        first = _valid_rating(row.get(first_field), first_max)
        second = _valid_rating(row.get(second_field), second_max)
        if first is not None and second is not None:
            pairs.append((first, second))

    result = {
        'sample_size': len(pairs),
        'minimum_sample_size': minimum_pairs,
        'coefficient': None,
        'direction': 'insufficient_data',
    }
    if len(pairs) < minimum_pairs:
        return result

    first_values, second_values = zip(*pairs)
    first_mean = sum(first_values) / len(first_values)
    second_mean = sum(second_values) / len(second_values)
    first_variance = sum((value - first_mean) ** 2 for value in first_values)
    second_variance = sum((value - second_mean) ** 2 for value in second_values)
    if not first_variance or not second_variance:
        result['direction'] = 'not_calculable'
        return result

    covariance = sum(
        (first - first_mean) * (second - second_mean)
        for first, second in pairs
    )
    coefficient = covariance / math.sqrt(first_variance * second_variance)
    coefficient = max(-1.0, min(1.0, coefficient))
    result['coefficient'] = round(coefficient, 3)
    result['direction'] = (
        'positive' if coefficient > 0
        else 'negative' if coefficient < 0
        else 'none'
    )
    return result


def _trend(daily_scores: dict[date, list[float]], threshold: float) -> tuple[str, float | None]:
    points = [
        (day, _average(scores))
        for day, scores in sorted(daily_scores.items())
        if scores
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


def _period_summary(
    rows: list[dict[str, Any]],
    period_start: date,
    period_end: date,
    label: str,
) -> dict[str, Any]:
    stress_scores = [
        score
        for row in rows
        if (score := _valid_rating(row.get('stress_level'), 10)) is not None
    ]
    return {
        'label': label,
        'period_start': period_start.isoformat(),
        'period_end': period_end.isoformat(),
        'record_count': len(rows),
        'valid_stress_count': len(stress_scores),
        'average_stress': _average(stress_scores),
    }


def _build_analysis(
    rows: list[dict[str, Any]],
    previous_rows: list[dict[str, Any]],
    start_date: date,
    end_date: date,
    elevated_threshold: int,
    trend_threshold: float,
    minimum_association_samples: int,
) -> dict[str, Any]:
    stress_scores = [
        score
        for row in rows
        if (score := _valid_rating(row.get('stress_level'), 10)) is not None
    ]
    previous_stress_scores = [
        score
        for row in previous_rows
        if (score := _valid_rating(row.get('stress_level'), 10)) is not None
    ]
    average_stress = _average(stress_scores)
    previous_average = _average(previous_stress_scores)
    difference = (
        round(average_stress - previous_average, 2)
        if average_stress is not None and previous_average is not None
        else None
    )

    daily_rows: dict[date, list[dict[str, Any]]] = defaultdict(list)
    daily_scores: dict[date, list[float]] = defaultdict(list)
    reported_categories = Counter()
    elevated_categories = Counter()
    elevated_count = 0
    for row in rows:
        entry_date = _local_date(row.get('created_at'))
        if entry_date is None or not start_date <= entry_date <= end_date:
            continue
        daily_rows[entry_date].append(row)
        stress = _valid_rating(row.get('stress_level'), 10)
        if stress is None:
            continue
        daily_scores[entry_date].append(stress)
        categories = _trigger_categories(row.get('triggers_factors'))
        reported_categories.update(categories)
        if stress >= elevated_threshold:
            elevated_count += 1
            elevated_categories.update(categories)

    daily_summaries = [
        _period_summary(daily_rows[day], day, day, day.isoformat())
        for day in sorted(daily_rows)
    ]

    weekly_rows: dict[date, list[dict[str, Any]]] = defaultdict(list)
    monthly_rows: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for day, day_rows in daily_rows.items():
        week_start = day - timedelta(days=day.weekday())
        weekly_rows[week_start].extend(day_rows)
        monthly_rows[day.replace(day=1)].extend(day_rows)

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

    associations = {
        'stress_mood': _correlation(
            rows, 'stress_level', 'mood_score', 10, 10, minimum_association_samples,
        ),
        'stress_sleep': _correlation(
            rows, 'stress_level', 'sleep_quality', 10, 5, minimum_association_samples,
        ),
        'stress_energy': _correlation(
            rows, 'stress_level', 'energy_level', 10, 10, minimum_association_samples,
        ),
    }
    stress_trend, stress_slope = _trend(daily_scores, trend_threshold)
    distinct_days = len(daily_scores)
    if not stress_scores:
        sufficiency_level = 'insufficient'
    elif distinct_days < 3:
        sufficiency_level = 'limited'
    elif len(stress_scores) < minimum_association_samples:
        sufficiency_level = 'developing'
    else:
        sufficiency_level = 'adequate'

    observations = []
    most_frequent_categories = _most_frequent_categories(reported_categories)
    if most_frequent_categories:
        category_names = [item['category'].title() for item in most_frequent_categories]
        category_label = ', '.join(category_names)
        category_verb = 'was' if len(category_names) == 1 else 'were'
        top_count = most_frequent_categories[0]['count']
        observations.append({
            'type': 'reported_trigger_category',
            'text': (
                f'{category_label} {category_verb} the most frequently recorded factor '
                f'category ({top_count} check-ins) during the selected period.'
            ),
            'evidence_count': top_count,
            'categories': [item['category'] for item in most_frequent_categories],
        })
    elevated_top_categories = _most_frequent_categories(elevated_categories)
    if elevated_top_categories:
        category_names = [item['category'].title() for item in elevated_top_categories]
        category_verb = 'was' if len(category_names) == 1 else 'were'
        observations.append({
            'type': 'factors_recorded_with_elevated_stress',
            'text': (
                f'{", ".join(category_names)} {category_verb} recorded most often alongside '
                f'stress ratings at or above {elevated_threshold}/10. This does not '
                'show that these factors caused stress.'
            ),
            'evidence_count': elevated_top_categories[0]['count'],
            'categories': [item['category'] for item in elevated_top_categories],
        })
    if average_stress is not None and previous_average is not None:
        if difference > 0:
            change_text = f'{difference:g} points higher'
        elif difference < 0:
            change_text = f'{abs(difference):g} points lower'
        else:
            change_text = 'unchanged'
        observations.append({
            'type': 'period_comparison',
            'text': f'Average reported stress was {change_text} than in the previous period.',
            'evidence_count': len(stress_scores),
        })
    if stress_trend in ('increasing', 'decreasing'):
        trend_word = 'upward' if stress_trend == 'increasing' else 'downward'
        observations.append({
            'type': 'recorded_trend',
            'text': (
                f'Daily recorded stress averages are trending {trend_word} '
                f'by {abs(stress_slope):g} points per day.'
            ),
            'evidence_count': distinct_days,
        })
    if elevated_count >= 3:
        observations.append({
            'type': 'repeated_elevated_stress',
            'text': (
                f'Stress was recorded at or above {elevated_threshold}/10 '
                f'on {elevated_count} check-ins during the selected period.'
            ),
            'evidence_count': elevated_count,
        })
    for name, result in associations.items():
        coefficient = result['coefficient']
        if coefficient is None or abs(coefficient) < 0.3:
            continue
        labels = {
            'stress_mood': ('stress', 'mood'),
            'stress_sleep': ('stress', 'sleep quality'),
            'stress_energy': ('stress', 'energy'),
        }
        stress_label, other_label = labels[name]
        relationship = 'positive' if coefficient > 0 else 'negative'
        observations.append({
            'type': 'recorded_association',
            'text': (
                f'Recorded {stress_label} and {other_label} ratings showed a '
                f'{relationship} association (r={coefficient}) across '
                f'{result["sample_size"]} check-ins. This does not show that '
                'one caused the other.'
            ),
            'evidence_count': result['sample_size'],
        })

    return {
        'period': {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
            'days': (end_date - start_date).days + 1,
        },
        'record_count': len(rows),
        'valid_stress_count': len(stress_scores),
        'average_stress': average_stress,
        'previous_period_average': previous_average,
        'period_comparison': {
            'record_count': len(previous_rows),
            'average_stress': previous_average,
            'difference': difference,
            'percentage_change': _percentage_change(average_stress, previous_average),
        },
        'daily_summaries': daily_summaries,
        'weekly_summaries': weekly_summaries,
        'monthly_summaries': monthly_summaries,
        'elevated_threshold': elevated_threshold,
        'elevated_entry_count': elevated_count,
        'repeated_elevated_stress': elevated_count >= 3,
        'reported_trigger_categories': dict(sorted(reported_categories.items())),
        'elevated_stress_trigger_categories': dict(sorted(elevated_categories.items())),
        'most_frequent_reported_categories': most_frequent_categories,
        'most_frequent_elevated_stress_categories': elevated_top_categories,
        'associations': associations,
        'trend_direction': stress_trend,
        'trend_slope_points_per_day': stress_slope,
        'observations': observations,
        'data_sufficiency': {
            'level': sufficiency_level,
            'valid_stress_count': len(stress_scores),
            'distinct_days_with_stress': distinct_days,
            'minimum_days_for_trend': 3,
            'minimum_pairs_for_association': minimum_association_samples,
        },
        'limitations': [
            'Stress levels and factors reflect only the user-reported check-ins in this date range.',
            'Recorded factors are categorized from user-entered tags and text; they are not established causes.',
            'Correlations are descriptive associations, not evidence of causation or clinical findings.',
            'Associations are omitted when there are too few paired records or no rating variance.',
        ],
    }


def analyze_stress(
    user: AbstractBaseUser,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    elevated_threshold: int = 7,
    trend_threshold: float = 0.1,
    minimum_association_samples: int = 5,
) -> dict[str, Any]:
    """Return descriptive stress summaries for one authenticated user."""
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for stress analysis.')
    start_date = _validate_date(start_date, 'start_date')
    end_date = _validate_date(end_date, 'end_date')
    if isinstance(elevated_threshold, bool) or not isinstance(elevated_threshold, int):
        raise ValueError('elevated_threshold must be an integer from 1 to 10.')
    if not 1 <= elevated_threshold <= 10:
        raise ValueError('elevated_threshold must be an integer from 1 to 10.')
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

    def get_rows(range_start: date, range_end: date) -> list[dict[str, Any]]:
        return list(
            MoodEntry.objects.filter(
                user=user,
                created_at__date__range=(range_start, range_end),
            ).values(*_STRESS_FIELDS)
        )

    current_rows = get_rows(start_date, end_date)
    previous_rows = get_rows(previous_start, previous_end)
    return _build_analysis(
        current_rows,
        previous_rows,
        start_date,
        end_date,
        elevated_threshold,
        float(trend_threshold),
        minimum_association_samples,
    )
