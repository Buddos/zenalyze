from datetime import date, datetime, timedelta
import hashlib
import json
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils import timezone

from apps.wellness_ai.engines.emotion_analyzer import analyze_emotions
from apps.wellness_ai.engines.lifestyle_analyzer import analyze_lifestyle
from apps.wellness_ai.engines.mood_analyzer import analyze_mood
from apps.wellness_ai.engines.stress_analyzer import analyze_stress
from apps.wellness_ai.models import AIModelRun, WellnessInsight


_TITLES = {
    'period_comparison': 'Change across periods',
    'recorded_trend': 'Recorded trend',
    'missing_scores': 'Incomplete mood ratings',
    'reported_trigger_category': 'Frequently recorded factor',
    'factors_recorded_with_elevated_stress': 'Factors recorded alongside elevated stress',
    'repeated_elevated_stress': 'Repeated elevated stress ratings',
    'recorded_association': 'Recorded association',
    'recurring_emotion': 'Recurring emotion pattern',
    'recorded_emotion_valence': 'Emotion-label overview',
    'emotion_period_change': 'Emotion change across periods',
    'emotion_factor_cooccurrence': 'Emotion and factor co-recording',
    'sleep_mood_group_comparison': 'Sleep and mood comparison',
    'activity_day_comparison': 'Activity-day comparison',
}
_NEXT_STEPS = {
    'mood': (
        'Reflect on what routines or supports felt useful during this period; '
        'the recorded pattern is not a prediction.'
    ),
    'stress': (
        'Consider a small, manageable step that feels supportive to you. '
        'These records do not establish a cause.'
    ),
    'emotions': (
        'Use this as a private reflection prompt and consider the context '
        'around the check-ins, without treating the count as a diagnosis.'
    ),
    'lifestyle': (
        'Use the comparison as a reflection prompt. It does not show that '
        'sleep, energy, or activity caused the other recorded changes.'
    ),
}


def _validated_date(value: date | None, field_name: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f'{field_name} must be a date.')
    return value


def _evidence_count(
    source: str,
    observation: dict[str, Any],
    analysis: dict[str, Any],
) -> int:
    if isinstance(observation.get('evidence_count'), int):
        return observation['evidence_count']
    if source == 'mood':
        return analysis['valid_score_count']
    if source == 'stress':
        return analysis['valid_stress_count']
    if source == 'emotions':
        return analysis['emotion_record_count']
    return analysis['record_count']


def _safe_evidence_details(observation: dict[str, Any]) -> dict[str, Any]:
    allowed_fields = (
        'categories',
        'emotions',
        'emotion',
        'factor_category',
        'metric',
        'change',
        'higher_sleep_check_ins',
        'lower_sleep_check_ins',
    )
    return {
        field: observation[field]
        for field in allowed_fields
        if field in observation
    }


def _format_insight(
    source: str,
    observation: dict[str, Any],
    analysis: dict[str, Any],
    index: int,
) -> dict[str, Any]:
    observation_type = observation['type']
    evidence_count = _evidence_count(source, observation, analysis)
    return {
        'id': f'{source}:{observation_type}:{index}',
        'source': source,
        'type': observation_type,
        'title': _TITLES.get(observation_type, 'Wellness pattern'),
        'what_was_observed': observation['text'],
        'period': analysis['period'],
        'supporting_records': {
            'evidence_count': evidence_count,
            'period_record_count': analysis['record_count'],
            'measure': observation.get('metric', observation_type),
            'details': _safe_evidence_details(observation),
        },
        'data_sufficiency': analysis['data_sufficiency'],
        'recommended_next_step': _NEXT_STEPS[source],
    }


def _coverage(analyses: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        'mood': {
            'record_count': analyses['mood']['record_count'],
            'usable_rating_count': analyses['mood']['valid_score_count'],
            'data_sufficiency': analyses['mood']['data_sufficiency'],
        },
        'stress': {
            'record_count': analyses['stress']['record_count'],
            'usable_rating_count': analyses['stress']['valid_stress_count'],
            'data_sufficiency': analyses['stress']['data_sufficiency'],
        },
        'emotions': {
            'record_count': analyses['emotions']['record_count'],
            'labeled_check_in_count': analyses['emotions']['emotion_record_count'],
            'data_sufficiency': analyses['emotions']['data_sufficiency'],
        },
        'lifestyle': {
            'record_count': analyses['lifestyle']['record_count'],
            'sleep_rating_count': analyses['lifestyle']['ratings']['sleep_quality']['record_count'],
            'energy_rating_count': analyses['lifestyle']['ratings']['energy_level']['record_count'],
            'completed_activity_count': analyses['lifestyle']['activity']['completed_session_count'],
            'data_sufficiency': analyses['lifestyle']['data_sufficiency'],
        },
    }


def generate_personalized_insights(
    user: AbstractBaseUser,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    """Synthesize private, evidence-linked observations without an external AI call."""
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for wellness insights.')
    start_date = _validated_date(start_date, 'start_date')
    end_date = _validated_date(end_date, 'end_date')
    end_date = end_date or timezone.localdate()
    start_date = start_date or end_date - timedelta(days=29)
    if start_date > end_date:
        raise ValueError('start_date must be on or before end_date.')

    analyses = {
        'mood': analyze_mood(user, start_date=start_date, end_date=end_date),
        'stress': analyze_stress(user, start_date=start_date, end_date=end_date),
        'emotions': analyze_emotions(user, start_date=start_date, end_date=end_date),
        'lifestyle': analyze_lifestyle(user, start_date=start_date, end_date=end_date),
    }
    insights = []
    for source, analysis in analyses.items():
        for index, observation in enumerate(analysis['observations'], start=1):
            insights.append(_format_insight(source, observation, analysis, index))

    mood_analysis = analyses['mood']
    latest_mood_date = max(
        (
            date.fromisoformat(item['label'])
            for item in mood_analysis['daily_summaries']
        ),
        default=None,
    )
    today = timezone.localdate()
    if latest_mood_date is None:
        insights.append({
            'id': 'coverage:no_mood_check_ins',
            'source': 'mood',
            'type': 'no_mood_check_ins',
            'title': 'No mood check-ins in this period',
            'what_was_observed': 'No mood check-ins were recorded in the selected period, so there is not enough information to identify personal patterns.',
            'period': mood_analysis['period'],
            'supporting_records': {
                'evidence_count': 0,
                'period_record_count': 0,
                'measure': 'mood check-ins',
                'details': {},
            },
            'data_sufficiency': {
                'level': 'insufficient',
                'record_count': 0,
            },
            'recommended_next_step': (
                'If it feels useful, you can start with one check-in. '
                'Daily logging is optional.'
            ),
        })
    elif (
        latest_mood_date is not None
        and start_date <= today <= end_date
        and (today - latest_mood_date).days >= 3
    ):
        days_since_check_in = (today - latest_mood_date).days
        insights.append({
            'id': 'coverage:check_in_gap',
            'source': 'mood',
            'type': 'check_in_gap',
            'title': 'A pause in mood check-ins',
            'what_was_observed': (
                f'No mood check-in has been recorded for {days_since_check_in} '
                f'days; the latest in this period was {latest_mood_date.isoformat()}.'
            ),
            'period': mood_analysis['period'],
            'supporting_records': {
                'evidence_count': 0,
                'period_record_count': mood_analysis['record_count'],
                'measure': 'days since latest check-in',
                'details': {
                    'days_since_check_in': days_since_check_in,
                    'latest_check_in_date': latest_mood_date.isoformat(),
                },
            },
            'data_sufficiency': mood_analysis['data_sufficiency'],
            'recommended_next_step': (
                'If a check-in would be useful to you, you can return when '
                'you are ready. There is no need to log every day.'
            ),
        })

    return {
        'period': mood_analysis['period'],
        'insights': insights,
        'data_coverage': _coverage(analyses),
        'limitations': [
            'Insights are generated from structured records belonging to the signed-in user and are not sent to an external AI service.',
            'Observations are descriptive, not diagnoses or proof that one factor caused another.',
            'Journal text, gratitude notes, and original free-text triggers are not read or included.',
            'Data-sufficiency levels describe record coverage, not clinical confidence or risk.',
        ],
    }


def generate_and_store_insights(
    user: AbstractBaseUser,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    """Persist deduplicated structured insights and an auditable engine run."""
    run = AIModelRun.objects.create(
        user=user,
        engine_name='wellness_insight_service',
        engine_version='1',
        analysis_period={
            'start_date': start_date.isoformat() if start_date else None,
            'end_date': end_date.isoformat() if end_date else None,
        },
    )
    try:
        result = generate_personalized_insights(
            user,
            start_date=start_date,
            end_date=end_date,
        )
        for item in result['insights']:
            fingerprint_payload = json.dumps(
                {
                    'category': item['source'],
                    'type': item['type'],
                    'title': item['title'],
                    'description': item['what_was_observed'],
                    'evidence': item['supporting_records'],
                    'engine_version': '1',
                },
                sort_keys=True,
                separators=(',', ':'),
            )
            fingerprint = hashlib.sha256(fingerprint_payload.encode()).hexdigest()
            WellnessInsight.objects.get_or_create(
                user=user,
                fingerprint=fingerprint,
                period_start=date.fromisoformat(item['period']['start_date']),
                period_end=date.fromisoformat(item['period']['end_date']),
                defaults={
                    'category': item['source'],
                    'insight_type': item['type'],
                    'title': item['title'],
                    'description': item['what_was_observed'],
                    'evidence': item['supporting_records'],
                    'data_sufficiency': item['data_sufficiency'],
                    'recommended_next_step': item['recommended_next_step'],
                    'engine_version': '1',
                },
            )

        persisted = list(
            WellnessInsight.objects.filter(
                user=user,
                period_start=date.fromisoformat(result['period']['start_date']),
                period_end=date.fromisoformat(result['period']['end_date']),
                is_dismissed=False,
            ).order_by('-created_at')
        )
        result['insights'] = [
            {
                'id': str(item.pk),
                'source': item.category,
                'type': item.insight_type,
                'title': item.title,
                'what_was_observed': item.description,
                'period': {
                    'start_date': item.period_start.isoformat(),
                    'end_date': item.period_end.isoformat(),
                },
                'supporting_records': item.evidence,
                'data_sufficiency': item.data_sufficiency,
                'recommended_next_step': item.recommended_next_step,
                'is_read': item.is_read,
            }
            for item in persisted
        ]
    except Exception:
        run.execution_status = 'failed'
        run.error_details = 'analysis_failed'
        run.completed_at = timezone.now()
        run.save(update_fields=('execution_status', 'error_details', 'completed_at'))
        raise

    run.execution_status = 'succeeded'
    run.analysis_period = result['period']
    run.completed_at = timezone.now()
    run.save(update_fields=('execution_status', 'analysis_period', 'completed_at'))
    return result
