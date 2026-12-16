from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils import timezone

from apps.wellness.models import MoodEntry
from .stress_analyzer import _trigger_categories


_EMOTION_FIELDS = (
    'created_at',
    'primary_emotion',
    'secondary_emotion',
    'triggers_factors',
)
_EMOTION_VALENCE = {
    'happy': 'positive',
    'calm': 'positive',
    'grateful': 'positive',
    'motivated': 'positive',
    'relieved': 'positive',
    'hopeful': 'positive',
    'loved': 'positive',
    'joyful': 'positive',
    'excited': 'positive',
    'peaceful': 'positive',
    'content': 'positive',
    'proud': 'positive',
    'inspired': 'positive',
    'okay': 'neutral',
    'fine': 'neutral',
    'neutral': 'neutral',
    'numb': 'neutral',
    'mixed': 'neutral',
    'uncertain': 'neutral',
    'tired': 'difficult',
    'anxious': 'difficult',
    'stressed': 'difficult',
    'sad': 'difficult',
    'lonely': 'difficult',
    'worried': 'difficult',
    'angry': 'difficult',
    'frustrated': 'difficult',
    'overwhelmed': 'difficult',
    'afraid': 'difficult',
    'disappointed': 'difficult',
    'exhausted': 'difficult',
}
_VALENCE_GROUPS = ('positive', 'difficult', 'neutral', 'unclassified')


def _validated_date(value: date | None, field_name: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f'{field_name} must be a date.')
    return value


def _local_date(value: Any) -> date | None:
    if not isinstance(value, datetime):
        return None
    if timezone.is_aware(value):
        return timezone.localtime(value).date()
    return value.date()


def _record_emotions(row: dict[str, Any]) -> set[str]:
    return {
        emotion.strip().casefold()
        for field in ('primary_emotion', 'secondary_emotion')
        if isinstance(emotion := row.get(field), str) and emotion.strip()
    }


def _valence_counts(emotion_counts: Counter) -> dict[str, int]:
    counts = dict.fromkeys(_VALENCE_GROUPS, 0)
    for emotion, count in emotion_counts.items():
        counts[_EMOTION_VALENCE.get(emotion, 'unclassified')] += count
    return counts


def _top_emotions(emotion_counts: Counter) -> list[dict[str, Any]]:
    if not emotion_counts:
        return []
    highest_count = max(emotion_counts.values())
    return [
        {'emotion': emotion, 'count': count}
        for emotion, count in sorted(emotion_counts.items())
        if count == highest_count
    ]


def _build_analysis(
    rows: list[dict[str, Any]],
    previous_rows: list[dict[str, Any]],
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    current_emotions = Counter()
    previous_emotions = Counter()
    daily_rows: dict[date, list[set[str]]] = defaultdict(list)
    factor_emotions = Counter()
    emotion_record_count = 0

    for row in previous_rows:
        previous_emotions.update(_record_emotions(row))

    for row in rows:
        entry_date = _local_date(row.get('created_at'))
        if entry_date is None or not start_date <= entry_date <= end_date:
            continue
        emotions = _record_emotions(row)
        current_emotions.update(emotions)
        daily_rows[entry_date].append(emotions)
        if emotions:
            emotion_record_count += 1
            for category in _trigger_categories(row.get('triggers_factors')):
                for emotion in emotions:
                    factor_emotions[(category, emotion)] += 1

    emotion_changes = []
    for emotion in sorted(set(current_emotions) | set(previous_emotions)):
        previous_count = previous_emotions[emotion] if previous_rows else None
        current_count = current_emotions[emotion]
        emotion_changes.append({
            'emotion': emotion,
            'current_count': current_count,
            'previous_count': previous_count,
            'change': (
                current_count - previous_count
                if previous_count is not None
                else None
            ),
        })

    daily_summaries = []
    for day, records in sorted(daily_rows.items()):
        daily_emotions = Counter()
        for emotions in records:
            daily_emotions.update(emotions)
        daily_summaries.append({
            'date': day.isoformat(),
            'record_count': len(records),
            'emotion_counts': dict(sorted(daily_emotions.items())),
            'valence_counts': _valence_counts(daily_emotions),
        })

    cooccurrences = [
        {
            'factor_category': category,
            'emotion': emotion,
            'record_count': count,
        }
        for (category, emotion), count in sorted(factor_emotions.items())
    ]
    current_valence = _valence_counts(current_emotions)
    previous_valence = _valence_counts(previous_emotions)
    total_emotion_records = emotion_record_count
    total_emotion_mentions = sum(current_emotions.values())
    categorized_mentions = sum(
        current_valence[valence]
        for valence in ('positive', 'difficult', 'neutral')
    )
    if total_emotion_records == 0:
        sufficiency_level = 'insufficient'
    elif total_emotion_records < 3:
        sufficiency_level = 'limited'
    elif total_emotion_records < 7:
        sufficiency_level = 'developing'
    else:
        sufficiency_level = 'adequate'

    observations = []
    top_emotions = _top_emotions(current_emotions)
    if top_emotions and top_emotions[0]['count'] >= 2:
        labels = [item['emotion'] for item in top_emotions]
        label_verb = 'was' if len(labels) == 1 else 'were'
        label_noun = 'label' if len(labels) == 1 else 'labels'
        observations.append({
            'type': 'recurring_emotion',
            'text': (
                f'{", ".join(labels)} {label_verb} the most frequently recorded '
                f'emotion {label_noun} ({top_emotions[0]["count"]} check-ins).'
            ),
            'evidence_count': top_emotions[0]['count'],
            'emotions': labels,
        })

    if categorized_mentions:
        observations.append({
            'type': 'recorded_emotion_valence',
            'text': (
                f'Of {categorized_mentions} emotion labels recognized by the '
                f'wellness lexicon, {current_valence["positive"]} were categorized '
                f'as positive, {current_valence["difficult"]} as difficult, and '
                f'{current_valence["neutral"]} as neutral.'
            ),
            'evidence_count': categorized_mentions,
        })

    changed_emotions = sorted(
        (
            item for item in emotion_changes
            if item['change'] not in (None, 0)
        ),
        key=lambda item: (-abs(item['change']), item['emotion']),
    )
    for item in changed_emotions[:3]:
        direction = 'more' if item['change'] > 0 else 'fewer'
        observations.append({
            'type': 'emotion_period_change',
            'text': (
                f'{item["emotion"]} was recorded in {abs(item["change"])} '
                f'{direction} check-ins than in the previous period.'
            ),
            'evidence_count': item['current_count'],
            'emotion': item['emotion'],
            'change': item['change'],
        })

    for item in cooccurrences:
        if item['record_count'] < 2:
            continue
        observations.append({
            'type': 'emotion_factor_cooccurrence',
            'text': (
                f'{item["emotion"]} was recorded alongside the '
                f'{item["factor_category"]} category in '
                f'{item["record_count"]} check-ins. Co-recording does not '
                'establish cause.'
            ),
            'evidence_count': item['record_count'],
            'emotion': item['emotion'],
            'factor_category': item['factor_category'],
        })

    return {
        'period': {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
            'days': (end_date - start_date).days + 1,
        },
        'record_count': len(rows),
        'emotion_record_count': total_emotion_records,
        'emotion_mention_count': total_emotion_mentions,
        'emotion_counts': dict(sorted(current_emotions.items())),
        'most_frequent_emotions': top_emotions,
        'valence_counts': current_valence,
        'valence_changes': [
            {
                'valence': valence,
                'current_count': current_valence[valence],
                'previous_count': (
                    previous_valence[valence] if previous_rows else None
                ),
                'change': (
                    current_valence[valence] - previous_valence[valence]
                    if previous_rows
                    else None
                ),
            }
            for valence in _VALENCE_GROUPS
        ],
        'emotional_state_changes': emotion_changes,
        'factor_emotion_cooccurrences': cooccurrences,
        'daily_summaries': daily_summaries,
        'observations': observations,
        'data_sufficiency': {
            'level': sufficiency_level,
            'emotion_record_count': total_emotion_records,
            'minimum_records_for_recurrence': 2,
            'minimum_records_for_developing_patterns': 3,
        },
        'limitations': [
            "This analysis uses only emotion labels and categorized factor tags from the user's check-ins.",
            'Valence groups use an exact-label wellness lexicon; unrecognized labels remain unclassified.',
            'Emotion labels and factor categories are self-reported and do not establish causes or diagnoses.',
            'Journal text, gratitude notes, and original free-text factor details are not included in results.',
            "Counts describe recorded check-ins, not the user's full emotional experience.",
        ],
    }


def analyze_emotions(
    user: AbstractBaseUser,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    """Return private, descriptive emotion patterns for one authenticated user."""
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for emotion analysis.')
    start_date = _validated_date(start_date, 'start_date')
    end_date = _validated_date(end_date, 'end_date')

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
            ).values(*_EMOTION_FIELDS)
        )

    current_rows = get_rows(start_date, end_date)
    previous_rows = get_rows(previous_start, previous_end)
    return _build_analysis(
        current_rows,
        previous_rows,
        start_date,
        end_date,
    )
