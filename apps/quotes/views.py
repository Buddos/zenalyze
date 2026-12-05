from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_POST
from urllib.parse import urlencode

from .models import Quote, QuoteUserInteraction


@login_required
def quotes_view(request):
    """Redirect legacy /quotes/ route to the unified Motivations page."""
    query = {}
    for key in ('category', 'favorite', 'page'):
        val = request.GET.get(key)
        if val:
            query[key] = val
    target = reverse('wellness:motivations')
    if query:
        target = f"{target}?{urlencode(query)}"
    return redirect(target)

@login_required
@require_POST
def toggle_favorite_api(request, quote_id):
    quote = get_object_or_404(Quote, id=quote_id)
    inter, created = QuoteUserInteraction.objects.get_or_create(user=request.user, quote=quote)
    inter.is_favorite = not inter.is_favorite
    inter.save(update_fields=['is_favorite'])
    return JsonResponse({'status': 'ok', 'is_favorite': inter.is_favorite})
