from datetime import date, datetime, time

from django.utils import timezone

from .financial_intelligence.engine import analyze_finances


def build_financial_insights(user, currency, *, today=None, start_date=None, display_symbol):
    as_of = today or timezone.localtime()
    if isinstance(as_of, date) and not isinstance(as_of, datetime):
        as_of = datetime.combine(as_of, time.min)
    if isinstance(as_of, datetime) and timezone.is_naive(as_of):
        as_of = timezone.make_aware(as_of, timezone.get_current_timezone())
    return analyze_finances(
        user,
        currency,
        as_of=as_of,
        start_date=start_date,
        display_symbol=display_symbol,
    )
