from django.urls import path

from . import views


app_name = 'zena_ai_api'

urlpatterns = [
    path('csrf/', views.csrf_view, name='csrf'),
    path('chat/', views.chat_view, name='chat'),
    path('feedback/', views.feedback_view, name='feedback'),
    path('tts/', views.tts_view, name='tts'),
]
