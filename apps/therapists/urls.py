from django.urls import path
from django.views.generic import RedirectView
from django.shortcuts import redirect
from . import views

app_name = 'therapists'


def redirect_to_pro(request, *args, **kwargs):
    return redirect('professional_portal:overview', permanent=True)


def redirect_room_to_pro(request, room_code):
    return redirect('professional_portal:session_room', room_code=room_code, permanent=True)


def redirect_wallet_get_or_execute_post(request, *args, **kwargs):
    if request.method == 'POST':
        return views.request_payout_view(request)
    return redirect_to_pro(request, *args, **kwargs)


def redirect_profile_get_or_execute_post(request, *args, **kwargs):
    if request.method == 'POST':
        return views.therapist_profile_update_view(request)
    return redirect_to_pro(request, *args, **kwargs)


urlpatterns = [
    path('therapy/', views.therapists_view, name='therapists'),
    path('therapy/', views.therapists_view, name='index'),
    path('therapists/', views.therapists_view, name='therapists_alias'),
    path('my-appointments/', views.my_appointments_view, name='my_appointments'),
    path('therapy/book/', views.book_session_view, name='book_session'),
    path('therapy/messages/<int:therapist_id>/', views.client_conversation_api, name='conversation_api'),
    path('therapy/wallet/', redirect_to_pro, name='wallet'),
    path('therapy/wallet/payout/', redirect_wallet_get_or_execute_post, name='request_payout'),
    path('therapy/session/<int:session_id>/complete/', views.complete_session_view, name='complete_session'),
    path('therapy/payments/webhook/<str:provider>/', views.payment_webhook_view, name='payment_webhook'),
    path('therapy/portal/', redirect_to_pro, name='portal_dashboard'),
    path('therapy/portal/register/', redirect_to_pro, name='portal_register'),
    path('therapy/portal/login/', redirect_to_pro, name='portal_login'),
    path('therapy/portal/profile/', redirect_profile_get_or_execute_post, name='portal_profile'),
    path('therapy/room/<str:room_code>/', redirect_room_to_pro, name='room'),
    path('therapy/room/<str:room_code>/signal/', views.therapy_room_signal_api, name='room_signal'),
]
