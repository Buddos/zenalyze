from django.urls import path

from . import views


app_name = 'zena_ai'

urlpatterns = [
    path('', views.app_view, name='app'),
]
