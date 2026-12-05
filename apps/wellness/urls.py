from django.urls import path
from . import views
from apps.core import views as core_views

app_name = 'wellness'

urlpatterns = [
    path('dashboard/', views.dashboard_view, name='dashboard'),
    path('mood-log/', views.mood_log_view, name='mood_log'),
    path('mood-log/<int:entry_id>/edit/', views.edit_mood_view, name='edit_mood'),
    path('journal/', views.journal_view, name='journal'),
    path('journal/favorite/<int:entry_id>/', views.toggle_journal_favorite, name='journal_toggle_favorite'),
    path('journal/favorite/<int:entry_id>/toggle/', views.toggle_journal_favorite, name='toggle_journal_favorite'),
    path('journal/delete/<int:entry_id>/', views.delete_journal_entry, name='journal_delete'),
    path('goals/', views.goals_view, name='goals'),
    path('goals/<int:goal_id>/progress/', views.update_goal_progress_view, name='update_goal_progress'),
    path('goals/<int:goal_id>/toggle/', views.toggle_goal_complete_view, name='toggle_goal_complete'),
    path('goals/<int:goal_id>/delete/', views.delete_goal_view, name='delete_goal'),
    path('exercises/', views.exercises_view, name='exercises'),
    path('exercises/session/start/<int:exercise_id>/', views.start_exercise_session_api, name='start_exercise_session'),
    path('exercises/session/<int:session_id>/progress/', views.update_exercise_session_api, name='update_exercise_session'),
    path('exercises/complete/<int:exercise_id>/', views.complete_exercise_api, name='complete_exercise'),
    path('analytics/', views.analytics_view, name='analytics'),
    path('history/', views.history_view, name='history'),
    path('financial/', views.financial_view, name='financial'),
    path('financial-planner/', views.financial_view, name='financial_planner'),
    path('financial/insights/', views.financial_insights_view, name='financial_insights'),
    path('financial/delete/<int:entry_id>/', views.delete_financial_entry, name='financial_delete'),
    path('relationships/', views.relationships_view, name='relationships'),
    path('relationships/<int:entry_id>/edit/', views.edit_relationship_view, name='edit_relationship'),
    path('motivations/', views.motivations_view, name='motivations'),
    path('motivations/complete/<int:motivation_id>/', views.complete_motivation_view, name='complete_motivation'),
    path('generate-report/', views.generate_report_view, name='generate_report'),
    path('generate-report/', views.generate_report_view, name='report'),
    path('crisis-help/', core_views.crisis_help_view, name='crisis_help'),
]
