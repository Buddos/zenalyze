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
]
