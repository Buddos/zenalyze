from django.urls import path
from django.views.generic import RedirectView

from . import views

app_name = 'professional_portal'

urlpatterns = [
    path('', views.overview, name='overview'),
    path('overview/', views.overview, name='overview_alt'),
    path('appointments/', views.appointments, name='appointments'),
    path('clients/', views.clients, name='clients'),
    path('clients/<int:client_id>/', views.client_detail, name='client_detail'),
    path('messages/', views.messages_view, name='messages'),
    path('availability/', views.availability, name='availability'),
    path('follow-ups/', views.follow_ups, name='follow_ups'),
    path('earnings/', views.earnings, name='earnings'),
    path('notes/', views.session_notes, name='session_notes'),
    path('insights/', views.insights, name='insights'),
    path('resources/', views.resources, name='resources'),
    path('groups/', views.groups, name='groups'),
    path('referrals/', views.referrals, name='referrals'),
    path('reports/', views.reports, name='reports'),
    path('settings/', views.settings_view, name='settings'),
    path('profile/', views.profile_settings, name='profile'),
    path('notifications/', views.portal_notifications, name='notifications'),
    path('notifications/feed/', views.portal_notifications_feed, name='notifications_feed'),
    path('notifications/read-all/', views.portal_notifications_read_all, name='notifications_read_all'),
    path('notifications/<int:notification_id>/read/', views.portal_notification_read, name='notification_read'),
    path('room/<str:room_code>/counselor/', views.session_room_entry, {'expected_role': 'counselor'}, name='counselor_session_room'),
    path('room/<str:room_code>/client/', views.session_room_entry, {'expected_role': 'client'}, name='client_session_room'),
    path('room/<str:room_code>/', views.session_room, name='session_room'),
    path('room/<str:room_code>/signal/', views.session_room_signal, name='session_room_signal'),
]
