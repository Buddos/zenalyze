from datetime import timedelta
import re
import uuid

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
    throttle_classes,
)
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.administration.models import CrisisResource
from apps.wellness_ai.engines.emotion_analyzer import analyze_emotions
from apps.wellness_ai.engines.lifestyle_analyzer import analyze_lifestyle
from apps.wellness_ai.engines.mood_analyzer import analyze_mood
from apps.wellness_ai.engines.recommendation_engine import get_wellness_recommendations
from apps.wellness_ai.engines.stress_analyzer import analyze_stress
from apps.wellness_ai.engines.trend_detector import detect_wellness_trends
from apps.wellness_ai.models import (
    AIActivityLog,
    AIConsent,
    AIConversation,
    AIMessage,
    AIModelRun,
    SupportRecommendation,
    WellbeingFlag,
    WellnessInsight,
)
from apps.wellness_ai.serializers import (
    AnalysisPeriodSerializer,
    ChatRequestSerializer,
    ConsentSerializer,
    ConsentUpdateSerializer,
    ConversationCreateSerializer,
    ConversationSerializer,
    InsightStatusSerializer,
    MessageSerializer,
    RecommendationSerializer,
    RecommendationStatusSerializer,
)
from apps.wellness_ai.services.assistant_service import (
    crisis_response,
    deterministic_response,
    get_controlled_context,
    is_urgent_message,
)
from apps.wellness_ai.services.audit_service import record_ai_activity
from apps.wellness_ai.services.goal_progress_service import get_goal_progress_summary
from apps.wellness_ai.services.insight_service import (
    generate_and_store_insights,
    generate_personalized_insights,
)
from apps.wellness_ai.services.llm_service import (
    ProviderUnavailable,
    generate_response,
    provider_configuration,
)
from apps.wellness_ai.services.response_validator import validate_assistant_response
from apps.wellness_ai.services.support_service import get_professional_support_summary


class WellnessAIThrottle(UserRateThrottle):
    scope = 'wellness_ai'


def _api(view):
    view = throttle_classes([WellnessAIThrottle])(view)
    view = permission_classes([IsAuthenticated])(view)
    return authentication_classes([SessionAuthentication])(view)


def _period(request):
    serializer = AnalysisPeriodSerializer(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    values = serializer.validated_data
    end_date = values.get('end_date') or timezone.localdate()
    start_date = values.get('start_date') or end_date - timedelta(days=29)
    if start_date > end_date:
        raise ValidationError({'date_range': 'start_date must be on or before end_date.'})
    if (end_date - start_date).days > 365:
        raise ValidationError({'date_range': 'Analysis periods cannot exceed 366 days.'})
    return start_date, end_date


def _run_analysis(user, engine_name, start_date, end_date, callback):
    run = AIModelRun.objects.create(
        user=user,
        engine_name=engine_name,
        engine_version='1',
        analysis_period={
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
        },
    )
    try:
        result = callback()
    except (ValueError, PermissionError):
        run.execution_status = 'failed'
        run.error_details = 'invalid_analysis_request'
        run.completed_at = timezone.now()
        run.save(update_fields=('execution_status', 'error_details', 'completed_at'))
        raise
    except Exception:
        run.execution_status = 'failed'
        run.error_details = 'analysis_failed'
        run.completed_at = timezone.now()
        run.save(update_fields=('execution_status', 'error_details', 'completed_at'))
        raise
    run.execution_status = 'succeeded'
    run.completed_at = timezone.now()
    run.save(update_fields=('execution_status', 'completed_at'))
    return result


def _clean_assistant_title(message):
    title = re.sub(r'\s+', ' ', message).strip()
    return title[:117] + '...' if len(title) > 120 else title


def _serialize_insight(insight):
    return {
        'id': str(insight.pk),
        'source': insight.category,
        'type': insight.insight_type,
        'title': insight.title,
        'what_was_observed': insight.description,
        'period': {
            'start_date': insight.period_start.isoformat(),
            'end_date': insight.period_end.isoformat(),
        },
        'supporting_records': insight.evidence,
        'data_sufficiency': insight.data_sufficiency,
        'recommended_next_step': insight.recommended_next_step,
        'is_read': insight.is_read,
        'created_at': insight.created_at,
    }


def _log_assistant_run(user, status_value, metadata=None, error_details=''):
    run = AIModelRun.objects.create(
        user=user,
        engine_name='assistant_response',
        engine_version='1',
        execution_status=status_value,
        analysis_period={},
        result_metadata=metadata or {},
        error_details=error_details,
        completed_at=timezone.now(),
    )
    return run


@api_view(['GET'])
@_api
def health_view(request):
    provider = provider_configuration()
    return Response({
        'status': 'ok',
        'deterministic_analysis': 'available',
        'assistant_provider_enabled': provider['enabled'],
        'assistant_provider_configured': provider['configured'],
        'external_processing_requires_user_consent': True,
    })


@api_view(['GET'])
@_api
def overview_view(request):
    start_date, end_date = _period(request)
    user = request.user

    def build():
        return {
            'period': {
                'start_date': start_date.isoformat(),
                'end_date': end_date.isoformat(),
            },
            'mood': analyze_mood(user, start_date=start_date, end_date=end_date),
            'stress': analyze_stress(user, start_date=start_date, end_date=end_date),
            'emotions': analyze_emotions(user, start_date=start_date, end_date=end_date),
            'lifestyle': analyze_lifestyle(user, start_date=start_date, end_date=end_date),
            'trends': detect_wellness_trends(user, start_date=start_date, end_date=end_date),
            'goal_progress': get_goal_progress_summary(
                user,
                start_date=start_date,
                end_date=end_date,
            ),
            'support_assessment': get_professional_support_summary(
                user,
                start_date=start_date,
                end_date=end_date,
            ),
        }

    return Response(_run_analysis(
        user,
        'wellness_overview',
        start_date,
        end_date,
        build,
    ))


def _analysis_endpoint(engine_name, analyze):
    @api_view(['GET'])
    @_api
    def endpoint(request):
        start_date, end_date = _period(request)
        result = _run_analysis(
            request.user,
            engine_name,
            start_date,
            end_date,
            lambda: analyze(
                request.user,
                start_date=start_date,
                end_date=end_date,
            ),
        )
        return Response(result)
    return endpoint


mood_analysis_view = _analysis_endpoint('mood_analysis', analyze_mood)
stress_analysis_view = _analysis_endpoint('stress_analysis', analyze_stress)
emotion_analysis_view = _analysis_endpoint('emotion_analysis', analyze_emotions)
trends_view = _analysis_endpoint('wellness_trends', detect_wellness_trends)


@api_view(['GET', 'POST'])
@_api
def insights_view(request):
    start_date, end_date = _period(request)
    if request.method == 'POST':
        result = generate_and_store_insights(
            request.user,
            start_date=start_date,
            end_date=end_date,
        )
    else:
        result = _run_analysis(
            request.user,
            'wellness_insight_preview',
            start_date,
            end_date,
            lambda: generate_personalized_insights(
                request.user,
                start_date=start_date,
                end_date=end_date,
            ),
        )
        stored_insights = WellnessInsight.objects.filter(
            user=request.user,
            period_start=start_date,
            period_end=end_date,
            is_dismissed=False,
        ).order_by('-created_at')
        if stored_insights.exists():
            result['insights'] = [
                _serialize_insight(item)
                for item in stored_insights
            ]
    return Response(result)


@api_view(['PATCH'])
@_api
def insight_status_view(request, insight_id):
    serializer = InsightStatusSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    insight = get_object_or_404(
        WellnessInsight,
        pk=insight_id,
        user=request.user,
    )
    for field, value in serializer.validated_data.items():
        setattr(insight, field, value)
    insight.save(update_fields=tuple(serializer.validated_data))
    record_ai_activity(
        request.user,
        'insight_updated',
        object_id=str(insight.pk),
        metadata=serializer.validated_data,
    )
    return Response({
        'id': str(insight.pk),
        'is_read': insight.is_read,
        'is_dismissed': insight.is_dismissed,
    })


@api_view(['GET'])
@_api
def recommendations_view(request):
    start_date, end_date = _period(request)
    data = _run_analysis(
        request.user,
        'recommendation_engine',
        start_date,
        end_date,
        lambda: get_wellness_recommendations(
            request.user,
            start_date=start_date,
            end_date=end_date,
        ),
    )
    results = []
    hrefs = {}
    with transaction.atomic():
        for item in data['recommendations']:
            recommendation, _ = SupportRecommendation.objects.get_or_create(
                user=request.user,
                fingerprint=item['fingerprint'],
                defaults={
                    'recommendation_type': item['recommendation_type'],
                    'title': item['title'],
                    'description': item['description'],
                    'reason': item['reason'],
                    'related_activity': item['related_activity'],
                    'related_group_session': item['related_group_session'],
                    'evidence': item['evidence'],
                },
            )
            if recommendation.status == 'dismissed':
                continue
            results.append(recommendation)
            hrefs[recommendation.fingerprint] = item['href']
    record_ai_activity(
        request.user,
        'recommendations_generated',
        metadata={
            'period_start': start_date.isoformat(),
            'period_end': end_date.isoformat(),
            'count': len(results),
        },
    )
    history = SupportRecommendation.objects.filter(
        user=request.user,
    ).select_related(
        'related_activity',
        'related_group_session',
    ).order_by('-created_at')[:50]
    return Response({
        'period': data['period'],
        'data_sufficiency': data['data_sufficiency'],
        'limitations': data['limitations'],
        'recommendations': RecommendationSerializer(
            results,
            many=True,
            context={'hrefs': hrefs},
        ).data,
        'history': RecommendationSerializer(
            history,
            many=True,
            context={'hrefs': hrefs},
        ).data,
    })


@api_view(['POST'])
@_api
def recommendation_status_view(request, recommendation_id, action):
    if action not in ('complete', 'dismiss'):
        raise ValidationError({'action': 'Choose complete or dismiss.'})
    recommendation = get_object_or_404(
        SupportRecommendation,
        pk=recommendation_id,
        user=request.user,
    )
    recommendation.status = 'completed' if action == 'complete' else 'dismissed'
    recommendation.completed_at = (
        timezone.now() if action == 'complete' else None
    )
    recommendation.save(update_fields=('status', 'completed_at'))
    record_ai_activity(
        request.user,
        f'recommendation_{action}d' if action == 'complete' else 'recommendation_dismissed',
        object_id=str(recommendation.pk),
    )
    return Response({
        'id': recommendation.pk,
        'status': recommendation.status,
        'completed_at': recommendation.completed_at,
    })


@api_view(['GET', 'POST'])
@_api
def support_assessment_view(request):
    start_date, end_date = _period(request)
    immediate_safety_concern = False
    if request.method == 'POST':
        value = request.data.get('immediate_safety_concern', False)
        if not isinstance(value, bool):
            raise ValidationError({
                'immediate_safety_concern': 'A boolean value is required.'
            })
        immediate_safety_concern = value
    result = _run_analysis(
        request.user,
        'wellbeing_assessment',
        start_date,
        end_date,
        lambda: get_professional_support_summary(
            request.user,
            start_date=start_date,
            end_date=end_date,
            immediate_safety_concern=immediate_safety_concern,
        ),
    )
    record_ai_activity(
        request.user,
        'support_assessment_run',
        metadata={
            'support_category': result['level'],
            'period_start': start_date.isoformat(),
            'period_end': end_date.isoformat(),
        },
    )
    if result['level'] in ('support_suggested', 'urgent'):
        flag = WellbeingFlag.objects.filter(
            user=request.user,
            support_category=result['level'],
            status='open',
        ).first()
        if flag is None:
            WellbeingFlag.objects.create(
                user=request.user,
                support_category=result['level'],
                reason=result['message'],
                supporting_evidence=result['evidence'],
            )
        else:
            flag.reason = result['message']
            flag.supporting_evidence = result['evidence']
            flag.save(update_fields=('reason', 'supporting_evidence'))
    if result['level'] == 'urgent':
        result['crisis_resources'] = list(
            CrisisResource.objects.filter(is_active=True).order_by('-priority').values(
                'resource_name',
                'phone_number',
                'sms_number',
                'website',
                'hours',
            )
        )
        result['urgent_action'] = (
            'Contact a local emergency service or trusted person now. This service '
            'does not automatically notify a counsellor or emergency responder.'
        )
    return Response(result)


@api_view(['DELETE'])
@_api
def delete_ai_data_view(request):
    with transaction.atomic():
        AIConversation.objects.filter(user=request.user).delete()
        WellnessInsight.objects.filter(user=request.user).delete()
        SupportRecommendation.objects.filter(user=request.user).delete()
        WellbeingFlag.objects.filter(user=request.user).delete()
        AIModelRun.objects.filter(user=request.user).delete()
        AIConsent.objects.filter(user=request.user).delete()
        AIActivityLog.objects.filter(user=request.user).delete()
        record_ai_activity(
            request.user,
            'ai_data_deleted',
            metadata={'scope': 'wellness_ai_records'},
        )
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(['GET', 'POST'])
@_api
def conversations_view(request):
    if request.method == 'GET':
        conversations = AIConversation.objects.filter(
            user=request.user,
            status='active',
        )
        return Response(ConversationSerializer(conversations, many=True).data)
    serializer = ConversationCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    conversation = AIConversation.objects.create(
        user=request.user,
        title=serializer.validated_data.get('title', ''),
    )
    record_ai_activity(
        request.user,
        'conversation_created',
        object_id=str(conversation.pk),
    )
    return Response(
        ConversationSerializer(conversation).data,
        status=status.HTTP_201_CREATED,
    )


@api_view(['GET', 'DELETE'])
@_api
def conversation_detail_view(request, conversation_id):
    conversation = get_object_or_404(
        AIConversation,
        pk=conversation_id,
        user=request.user,
    )
    if request.method == 'DELETE':
        conversation_id = str(conversation.pk)
        conversation.delete()
        record_ai_activity(
            request.user,
            'conversation_deleted',
            object_id=conversation_id,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
    return Response({
        'conversation': ConversationSerializer(conversation).data,
        'messages': MessageSerializer(
            conversation.messages.order_by('created_at', 'pk')[:200],
            many=True,
        ).data,
    })


@api_view(['GET'])
@_api
def conversation_messages_view(request, conversation_id):
    conversation = get_object_or_404(
        AIConversation,
        pk=conversation_id,
        user=request.user,
    )
    messages = conversation.messages.order_by('-created_at', '-pk')[:200]
    return Response(MessageSerializer(list(reversed(messages)), many=True).data)


@api_view(['POST'])
@_api
def assistant_chat_view(request):
    serializer = ChatRequestSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    message = serializer.validated_data['message']
    if is_urgent_message(message):
        response_text = crisis_response()
        conversation_id = serializer.validated_data.get('conversation_id')
        with transaction.atomic():
            conversation = (
                get_object_or_404(
                    AIConversation,
                    pk=conversation_id,
                    user=request.user,
                    status='active',
                )
                if conversation_id
                else AIConversation.objects.create(
                    user=request.user,
                    title=_clean_assistant_title(message),
                )
            )
            user_message = AIMessage.objects.create(
                conversation=conversation,
                sender='user',
                content=message,
            )
            assistant_message = AIMessage.objects.create(
                conversation=conversation,
                sender='assistant',
                content=response_text,
                response_status='safety_redirect',
            )
            flag = WellbeingFlag.objects.filter(
                user=request.user,
                support_category='urgent',
                status='open',
            ).first()
            if flag is None:
                WellbeingFlag.objects.create(
                    user=request.user,
                    support_category='urgent',
                    reason='The assistant routed an explicit safety concern to urgent human support.',
                    supporting_evidence={'source': 'explicit_assistant_message'},
                )
            conversation.updated_at = timezone.now()
            conversation.save(update_fields=('updated_at',))
        _log_assistant_run(request.user, 'succeeded', {'mode': 'safety_redirect'})
        record_ai_activity(
            request.user,
            'assistant_safety_redirect',
            object_id=str(conversation.pk),
        )
        return Response({
            'conversation': ConversationSerializer(conversation).data,
            'user_message': MessageSerializer(user_message).data,
            'assistant_message': MessageSerializer(assistant_message).data,
            'external_provider_used': False,
        })

    conversation_id = serializer.validated_data.get('conversation_id')
    conversation = (
        get_object_or_404(
            AIConversation,
            pk=conversation_id,
            user=request.user,
            status='active',
        )
        if conversation_id
        else AIConversation.objects.create(
            user=request.user,
            title=_clean_assistant_title(message),
        )
    )
    start_date = timezone.localdate() - timedelta(days=29)
    end_date = timezone.localdate()
    structured_context = get_controlled_context(
        request.user,
        message,
        start_date=start_date,
        end_date=end_date,
    )
    consent = AIConsent.objects.filter(
        user=request.user,
        consent_type='external_ai_processing',
        granted=True,
    ).first()
    provider = provider_configuration()
    external_provider_used = False
    response_status = 'complete'
    response_metadata = {'mode': 'deterministic'}
    try:
        if consent and provider['configured']:
            history = list(
                conversation.messages.order_by('-created_at', '-pk')
                .values('sender', 'content', 'metadata')[:24]
            )
            history.reverse()
            provider_history = [
                {
                    'role': 'assistant' if item['sender'] == 'assistant' else 'user',
                    'content': item['content'],
                }
                for item in history
                if item['metadata'].get('external_processing_consent') is True
            ]
            provider_history = provider_history[-8:]
            generated = generate_response(
                message,
                structured_context=structured_context,
                history=provider_history,
            )
            response_text = generated['content']
            response_status = 'complete'
            response_metadata = {
                'provider': generated['provider'],
                'model': generated['model'],
                'duration_ms': generated['duration_ms'],
                'input_tokens': generated['input_tokens'],
                'output_tokens': generated['output_tokens'],
            }
            external_provider_used = True
            run_status = 'succeeded'
            run_error = ''
        else:
            response_text = deterministic_response(message, structured_context)
            if consent and not provider['configured']:
                response_status = 'provider_unavailable'
                response_metadata = {'mode': 'deterministic_fallback'}
                run_status = 'failed'
                run_error = 'provider_unavailable'
            else:
                response_metadata = {
                    'mode': 'deterministic',
                    'external_processing_consent': False,
                }
                run_status = 'succeeded'
                run_error = ''
    except ProviderUnavailable:
        response_text = deterministic_response(message, structured_context)
        response_status = 'provider_unavailable'
        response_metadata = {'mode': 'deterministic_fallback'}
        run_status = 'failed'
        run_error = 'provider_unavailable'

    safe_response = validate_assistant_response(response_text)
    if safe_response is None:
        safe_response = deterministic_response(message, structured_context)
        response_status = 'provider_unavailable'
        response_metadata = {'mode': 'safe_fallback'}
        run_status = 'failed'
        run_error = 'response_validation_failed'

    with transaction.atomic():
        if not conversation.title:
            conversation.title = _clean_assistant_title(message)
            conversation.save(update_fields=('title', 'updated_at'))
        user_message = AIMessage.objects.create(
            conversation=conversation,
            sender='user',
            content=message,
            metadata={
                'external_processing_consent': bool(consent and provider['configured']),
            },
        )
        if external_provider_used:
            response_metadata['external_processing_consent'] = True
        assistant_message = AIMessage.objects.create(
            conversation=conversation,
            sender='assistant',
            content=safe_response,
            response_status=response_status,
            metadata=response_metadata,
        )
        conversation.updated_at = timezone.now()
        conversation.save(update_fields=('updated_at',))
    _log_assistant_run(request.user, run_status, response_metadata, run_error)
    record_ai_activity(
        request.user,
        'assistant_message_sent',
        object_id=str(conversation.pk),
        metadata={'external_provider_used': external_provider_used},
    )
    return Response({
        'conversation': ConversationSerializer(conversation).data,
        'user_message': MessageSerializer(user_message).data,
        'assistant_message': MessageSerializer(assistant_message).data,
        'external_provider_used': external_provider_used,
        'external_processing_consent': bool(consent),
        'provider_configured': provider['configured'],
    })


@api_view(['GET', 'POST'])
@_api
def consent_view(request):
    if request.method == 'GET':
        return Response(ConsentSerializer(
            AIConsent.objects.filter(user=request.user),
            many=True,
        ).data)
    serializer = ConsentUpdateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    values = serializer.validated_data
    consent, _ = AIConsent.objects.get_or_create(
        user=request.user,
        consent_type=values['consent_type'],
        defaults={'consent_version': values['consent_version']},
    )
    if values['granted']:
        consent.grant(values['consent_version'])
        event_type = 'external_ai_consent_granted'
    else:
        consent.withdraw()
        event_type = 'external_ai_consent_withdrawn'
    consent.save()
    record_ai_activity(
        request.user,
        event_type,
        object_id=str(consent.pk),
        metadata={'consent_version': consent.consent_version},
    )
    return Response(ConsentSerializer(consent).data)


@api_view(['DELETE'])
@_api
def consent_delete_view(request, consent_id):
    consent = get_object_or_404(
        AIConsent,
        pk=consent_id,
        user=request.user,
    )
    consent.withdraw()
    consent.save(update_fields=('granted', 'withdrawn_at', 'updated_at'))
    record_ai_activity(
        request.user,
        'external_ai_consent_withdrawn',
        object_id=str(consent.pk),
        metadata={'consent_version': consent.consent_version},
    )
    return Response(status=status.HTTP_204_NO_CONTENT)
