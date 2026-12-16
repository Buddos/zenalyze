from django.urls import path
from . import views

app_name = 'accounts'

urlpatterns = [
    path('auth/login/', views.login_view, name='login'),
    path('auth/register/', views.register_view, name='register'),
    path('auth/confirm', views.supabase_confirm_view, name='confirm'),
    path('auth/confirm/', views.supabase_confirm_view, name='confirm_slash'),
    path('auth/activate/<uidb64>/<token>/', views.activate_view, name='activate'),
    path('auth/logout/', views.logout_view, name='logout'),
    path('auth/forgot-password/', views.forgot_password_view, name='forgot_password'),
    path('auth/reset-password/', views.reset_password_view, name='reset_password'),
    path('auth/change-password-required/', views.force_password_change_view, name='force_password_change'),
    path('auth/google/', views.google_auth_view, name='google_auth'),
    path('suspended/', views.suspended_view, name='suspended'),
    path('profile/', views.profile_view, name='profile'),
    path('profile/avatar/<int:user_id>/', views.profile_avatar_view, name='profile_avatar'),
    path('settings/', views.settings_view, name='settings'),
    path('api/update-theme/', views.update_theme_api, name='update_theme'),
]
