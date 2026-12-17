from django.urls import path

from . import views


app_name = 'wellness_ai'

urlpatterns = [
    path('health/', views.health_view, name='health'),
    path('overview/', views.overview_view, name='overview'),
    path('mood-analysis/', views.mood_analysis_view, name='mood_analysis'),
    path('stress-analysis/', views.stress_analysis_view, name='stress_analysis'),
    path('emotion-analysis/', views.emotion_analysis_view, name='emotion_analysis'),
    path('trends/', views.trends_view, name='trends'),
    path('insights/', views.insights_view, name='insights'),
    path('insights/<int:insight_id>/', views.insight_status_view, name='insight_status'),
    path('recommendations/', views.recommendations_view, name='recommendations'),
    path(
        'recommendations/<int:recommendation_id>/<str:action>/',
        views.recommendation_status_view,
        name='recommendation_status',
    ),
    path('support-assessment/', views.support_assessment_view, name='support_assessment'),
    path('assistant/conversations/', views.conversations_view, name='conversations'),
    path(
        'assistant/conversations/<uuid:conversation_id>/',
        views.conversation_detail_view,
        name='conversation_detail',
    ),
    path(
        'assistant/conversations/<uuid:conversation_id>/messages/',
        views.conversation_messages_view,
        name='conversation_messages',
    ),
    path('assistant/chat/', views.assistant_chat_view, name='assistant_chat'),
    path('assistant/data/', views.delete_ai_data_view, name='delete_ai_data'),
    path('consent/', views.consent_view, name='consent'),
    path('consent/<int:consent_id>/', views.consent_delete_view, name='consent_delete'),
]
