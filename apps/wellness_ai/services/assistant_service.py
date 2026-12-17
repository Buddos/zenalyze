from datetime import date
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils import timezone

from apps.community.models import GroupCounsellingSession
from apps.therapists.models import Therapist
from apps.wellness_ai.engines.emotion_analyzer import analyze_emotions
from apps.wellness_ai.engines.mood_analyzer import analyze_mood
from apps.wellness_ai.engines.recommendation_engine import get_wellness_recommendations
from apps.wellness_ai.engines.stress_analyzer import analyze_stress
from apps.wellness_ai.services.goal_progress_service import get_goal_progress_summary
from apps.wellness_ai.services.response_validator import (
    expresses_immediate_safety_concern,
)


def _contains_any(text: str, phrases: tuple[str, ...]) -> bool:
    return any(phrase in text for phrase in phrases)


def get_controlled_context(
    user: AbstractBaseUser,
    message: str,
    *,
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    """Resolve narrow read-only assistant tools using only the authenticated user's identity."""
    normalized = message.casefold()
    context: dict[str, Any] = {}
    if _contains_any(normalized, ('mood', 'check-in', 'check in', 'wellness progress')):
        mood = analyze_mood(user, start_date=start_date, end_date=end_date)
        context['mood_summary'] = {
            'period': mood['period'],
            'record_count': mood['record_count'],
            'average_mood': mood['average_mood'],
            'previous_period_average': mood['previous_period_average'],
            'trend_direction': mood['trend_direction'],
            'data_sufficiency': mood['data_sufficiency'],
            'observations': mood['observations'],
        }
    if _contains_any(normalized, ('stress', 'trigger', 'sleep', 'energy')):
        stress = analyze_stress(user, start_date=start_date, end_date=end_date)
        context['stress_summary'] = {
            'period': stress['period'],
            'average_stress': stress['average_stress'],
            'most_frequent_reported_categories': stress['most_frequent_reported_categories'],
            'trend_direction': stress['trend_direction'],
            'data_sufficiency': stress['data_sufficiency'],
            'observations': stress['observations'],
        }
        if _contains_any(normalized, ('sleep', 'energy')):
            from apps.wellness_ai.engines.lifestyle_analyzer import analyze_lifestyle

            lifestyle = analyze_lifestyle(user, start_date=start_date, end_date=end_date)
            context['lifestyle_summary'] = {
                'ratings': lifestyle['ratings'],
                'sleep_mood_comparison': lifestyle['sleep_mood_comparison'],
                'activity': lifestyle['activity'],
                'data_sufficiency': lifestyle['data_sufficiency'],
            }
    if _contains_any(normalized, ('emotion', 'feeling', 'feelings', 'emotional')):
        emotions = analyze_emotions(user, start_date=start_date, end_date=end_date)
        context['emotion_patterns'] = {
            'emotion_counts': emotions['emotion_counts'],
            'most_frequent_emotions': emotions['most_frequent_emotions'],
            'data_sufficiency': emotions['data_sufficiency'],
            'observations': emotions['observations'],
        }
    if _contains_any(normalized, ('recommend', 'activity', 'exercise', 'practice')):
        recommendations = get_wellness_recommendations(
            user,
            start_date=start_date,
            end_date=end_date,
        )
        context['available_recommendations'] = [
            {
                'type': item['recommendation_type'],
                'title': item['title'],
                'description': item['description'],
                'reason': item['reason'],
                'href': item['href'],
            }
            for item in recommendations['recommendations']
        ]
    if _contains_any(normalized, ('goal', 'progress', 'activity', 'activities')):
        context['wellness_progress'] = get_goal_progress_summary(
            user,
            start_date=start_date,
            end_date=end_date,
        )
    if _contains_any(normalized, ('counsellor', 'counselor', 'therapist')):
        context['available_counsellors'] = list(
            Therapist.objects.filter(
                is_active=True,
                is_verified=True,
                user__is_active=True,
                user__role='therapist',
            ).order_by('-is_featured', 'display_order', 'name')
            .values('name', 'specialization', 'languages_spoken')[:5]
        )
    if _contains_any(normalized, ('group counselling', 'group counseling', 'group session')):
        context['upcoming_group_sessions'] = [
            {
                'title': item.title,
                'category': item.get_category_display(),
                'starts_at': timezone.localtime(item.starts_at).isoformat(),
            }
            for item in GroupCounsellingSession.objects.filter(
                status='scheduled',
                starts_at__gt=timezone.now(),
            ).order_by('starts_at')[:5]
        ]
    if _contains_any(normalized, ('how do i', 'where can i', 'help', 'zenalyze')):
        context['platform_help'] = {
            'mood_check_in': '/mood-log/',
            'guided_practices': '/exercises/',
            'private_journal': '/journal/',
            'counsellors': '/therapists/',
            'group_counselling': '/group-counselling/',
            'crisis_resources': '/crisis-help/',
        }
    return context


def crisis_response() -> str:
    return (
        "I'm sorry you're facing this. If you may be in immediate danger, contact "
        "your local emergency service now and reach out to someone you trust who can "
        "stay with you. Zenalyze cannot provide emergency care. You can also view "
        "the platform's crisis and emergency contacts at /crisis-help/. If you can, "
        "move to a safer place and tell a trusted person what is happening."
    )


def deterministic_response(message: str, context: dict[str, Any]) -> str:
    """Provide safe in-app help when external AI is unavailable or not consented."""
    normalized = message.casefold()
    if 'mood_summary' in context:
        mood = context['mood_summary']
        if mood['average_mood'] is None:
            return (
                'I could not find mood ratings in that period, so there is not enough '
                'recorded information to describe a pattern. You can check in whenever '
                'it feels useful; you do not need to log every day.'
            )
        comparison = mood['previous_period_average']
        change_text = (
            f" The previous period's average was {comparison:g}/10."
            if comparison is not None
            else ''
        )
        return (
            f"Your average recorded mood was {mood['average_mood']:g}/10 across "
            f"{mood['record_count']} check-ins.{change_text} This describes only "
            'what you chose to record; it is not a diagnosis or prediction.'
        )
    if 'stress_summary' in context:
        stress = context['stress_summary']
        categories = stress['most_frequent_reported_categories']
        category_text = (
            ', '.join(item['category'] for item in categories)
            if categories else 'no recurring factor category'
        )
        average = stress['average_stress']
        average_text = f'{average:g}/10' if average is not None else 'not available'
        return (
            f"Your average recorded stress was {average_text}; {category_text} "
            'was recorded most often in the selected period. These are self-reported '
            'associations and do not establish causes.'
        )
    if 'emotion_patterns' in context:
        emotions = context['emotion_patterns']['most_frequent_emotions']
        if not emotions:
            return 'No emotion labels were recorded in this period, so I cannot summarize an emotion pattern.'
        return (
            'The most frequently recorded emotion label(s) were '
            + ', '.join(item['emotion'] for item in emotions)
            + '. These are labels you chose, not a diagnosis or a complete picture of how you feel.'
        )
    if 'available_recommendations' in context:
        suggestions = context['available_recommendations']
        if not suggestions:
            return (
                'There are not enough structured check-ins or matching published activities '
                'to make a personalized suggestion yet. You can still browse optional '
                'practices at /exercises/ or explore support at /therapists/.'
            )
        return 'Here are optional suggestions you can consider: ' + '; '.join(
            f"{item['title']} ({item['href']})" for item in suggestions[:3]
        ) + '. Choose only what feels right for you.'
    if 'wellness_progress' in context:
        progress = context['wellness_progress']
        summary = progress['summary']
        return (
            f"You currently have {summary['active']} active goal(s) and "
            f"{summary['completed']} completed goal(s), with average progress "
            f"of {summary['average_progress']}%. This summary omits goal names "
            'and private notes; view your goals at /goals/ if you want more detail.'
        )
    if 'available_counsellors' in context:
        professionals = context['available_counsellors']
        if not professionals:
            return 'No verified counsellor profiles are currently listed. You can check again later at /therapists/ or use /crisis-help/ for urgent support.'
        return (
            'You can explore the verified counsellor directory at /therapists/ and '
            'choose whether to contact someone. Your wellness records are not shared '
            'with counsellors automatically.'
        )
    if 'upcoming_group_sessions' in context:
        return (
            'You can browse available group counselling sessions at /group-counselling/. '
            'Viewing them does not register you; participation is your choice.'
        )
    if 'platform_help' in context:
        return (
            'You can find mood check-ins at /mood-log/, guided practices at /exercises/, '
            'your private journal at /journal/, counsellors at /therapists/, and crisis '
            'resources at /crisis-help/.'
        )
    if 'progress' in normalized or 'goal' in normalized:
        return 'Your goals and activity summaries are available in Wellness & Insights at /analytics/. Your goal titles and private notes are not used in this chat.'
    return (
        "I'm here to help you navigate Zenalyze and reflect on your recorded wellness "
        'patterns. The optional language service is not currently available, but you '
        'can ask about your mood, stress, recorded emotions, or finding support.'
    )


def is_urgent_message(message: str) -> bool:
    return expresses_immediate_safety_concern(message)
