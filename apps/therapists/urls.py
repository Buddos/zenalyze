from django.urls import path
from . import views

app_name = 'therapists'

urlpatterns = [
    path('therapy/', views.therapists_view, name='therapists'),
    path('therapy/', views.therapists_view, name='index'),
    path('therapists/', views.therapists_view, name='therapists_alias'),
    path('therapy/book/', views.book_session_view, name='book_session'),
    path('therapy/wallet/', views.therapist_wallet_view, name='wallet'),
    path('therapy/wallet/payout/', views.request_payout_view, name='request_payout'),
    path('therapy/session/<int:session_id>/complete/', views.complete_session_view, name='complete_session'),
    path('therapy/payments/webhook/<str:provider>/', views.payment_webhook_view, name='payment_webhook'),
    path('therapy/portal/', views.therapist_portal_dashboard_view, name='portal_dashboard'),
    path('therapy/portal/register/', views.therapist_register_view, name='portal_register'),
    path('therapy/portal/login/', views.therapist_login_view, name='portal_login'),
    path('therapy/portal/profile/', views.therapist_profile_update_view, name='portal_profile'),
    path('therapy/room/<str:room_code>/', views.therapy_room_view, name='room'),
    path('therapy/room/<str:room_code>/signal/', views.therapy_room_signal_api, name='room_signal'),
]
