from rest_framework import serializers

from .models import AIConsent, AIConversation, AIMessage, SupportRecommendation


class AnalysisPeriodSerializer(serializers.Serializer):
    start_date = serializers.DateField(required=False)
    end_date = serializers.DateField(required=False)


class ChatRequestSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=4000, trim_whitespace=True)
    conversation_id = serializers.UUIDField(required=False)

    def validate_message(self, value):
        if not value:
            raise serializers.ValidationError('A message is required.')
        return value


class ConversationCreateSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=120, required=False, allow_blank=True)


class ConsentUpdateSerializer(serializers.Serializer):
    consent_type = serializers.ChoiceField(choices=('external_ai_processing',))
    granted = serializers.BooleanField()
    consent_version = serializers.CharField(max_length=32, default='1')


class RecommendationStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=(
            SupportRecommendation.STATUS_CHOICES[1][0],
            SupportRecommendation.STATUS_CHOICES[2][0],
        )
    )


class InsightStatusSerializer(serializers.Serializer):
    is_read = serializers.BooleanField(required=False)
    is_dismissed = serializers.BooleanField(required=False)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError('Provide at least one insight update.')
        return attrs


class ConversationSerializer(serializers.ModelSerializer):
    class Meta:
        model = AIConversation
        fields = ('id', 'title', 'status', 'created_at', 'updated_at')
        read_only_fields = fields


class MessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = AIMessage
        fields = ('id', 'sender', 'content', 'response_status', 'created_at')
        read_only_fields = fields


class ConsentSerializer(serializers.ModelSerializer):
    class Meta:
        model = AIConsent
        fields = (
            'id',
            'consent_type',
            'granted',
            'consent_version',
            'granted_at',
            'withdrawn_at',
        )
        read_only_fields = fields


class RecommendationSerializer(serializers.ModelSerializer):
    href = serializers.SerializerMethodField()
    related_activity_title = serializers.CharField(
        source='related_activity.title',
        read_only=True,
        default=None,
    )
    related_group_title = serializers.CharField(
        source='related_group_session.title',
        read_only=True,
        default=None,
    )

    class Meta:
        model = SupportRecommendation
        fields = (
            'id',
            'recommendation_type',
            'title',
            'description',
            'reason',
            'evidence',
            'status',
            'created_at',
            'completed_at',
            'href',
            'related_activity_title',
            'related_group_title',
        )
        read_only_fields = fields

    def get_href(self, instance):
        return self.context.get('hrefs', {}).get(instance.fingerprint)
