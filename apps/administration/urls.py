from django.urls import path
from . import views

app_name = 'administration'

urlpatterns = [
    path('admin-dashboard/', views.admin_dashboard_view, name='dashboard'),
    path('admin-portal/', views.admin_dashboard_view, name='dashboard_alias'),
    path('admin/users/', views.admin_users_view, name='users'),
    path('admin/users/<int:user_id>/toggle/', views.toggle_user_status_view, name='toggle_user_status'),
    path('admin/users/<int:user_id>/suspend/', views.suspend_user_view, name='suspend_user'),
    path('admin/users/<int:user_id>/unsuspend/', views.unsuspend_user_view, name='unsuspend_user'),
    path('admin/users/<int:user_id>/delete/', views.delete_user_view, name='delete_user'),
    path('admin/users/<int:user_id>/action/', views.execute_user_action_view, name='execute_user_action'),
    path('admin/users/<int:user_id>/role/', views.update_user_role_view, name='update_user_role'),
    path('admin/therapists/add/', views.admin_add_therapist_view, name='add_therapist'),
    path('admin/therapists/<int:therapist_id>/approve/', views.approve_therapist_view, name='approve_therapist'),
    path('admin/therapists/<int:therapist_id>/reject/', views.reject_therapist_view, name='reject_therapist'),
    path('admin/revenue/', views.admin_revenue_view, name='revenue'),
    path('admin/broadcast/', views.broadcast_notification_view, name='broadcast_notification'),
    path('admin/moderation/', views.admin_moderation_view, name='moderation'),
    path('admin/moderation/suspension/<int:suspension_id>/unblock/', views.unblock_suspension_view, name='unblock_suspension'),
    path('admin/moderation/<int:item_id>/<str:action>/', views.review_moderation_view, name='review_moderation'),
    path('admin/crisis-alerts/', views.admin_crisis_alerts_view, name='crisis_alerts'),
    path('admin/crisis-alerts/create/', views.create_crisis_alert_view, name='create_crisis_alert'),
    path('admin/crisis-alerts/<int:alert_id>/toggle/', views.toggle_crisis_alert_view, name='toggle_crisis_alert'),
    path('admin/settings/', views.admin_settings_view, name='settings'),
    path('admin/logs/', views.admin_logs_view, name='logs'),
]
