from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.utils import timezone

from apps.wellness.models import FinancialEntry


SUPPORTED_CURRENCIES = frozenset({'KES', 'USD', 'EUR'})
ZERO = Decimal('0')
ONE_HUNDRED = Decimal('100')
DEFAULT_HISTORY_MONTHS = 12


@dataclass(frozen=True)
class FinancialDataset:
    user_id: int
    currency: str
    as_of: datetime
    entries: tuple[FinancialEntry, ...]
    recent_transactions: tuple[FinancialEntry, ...]
    transaction_count: int

    @classmethod
    def for_user(cls, user, currency, *, as_of=None, start_date=None):
        if not getattr(user, 'is_authenticated', False):
            raise PermissionDenied('Financial analysis requires an authenticated user.')

        normalized_currency = str(currency).upper()
        if normalized_currency not in SUPPORTED_CURRENCIES:
            raise ValueError('Currency must be KES, USD or EUR.')

        current_time = as_of or timezone.localtime()
        if not isinstance(current_time, datetime):
            raise ValueError('The analysis date must be a datetime.')
        if timezone.is_naive(current_time):
            raise ValueError('The analysis date must be timezone-aware.')
        local_as_of = timezone.localtime(current_time)

        if start_date is not None and not isinstance(start_date, date):
            raise ValueError('The analysis start must be a date.')
        start = (
            timezone.make_aware(datetime.combine(start_date, time.min), local_as_of.tzinfo)
            if start_date is not None
            else shift_month(local_as_of, -(DEFAULT_HISTORY_MONTHS - 1))
        )
        transactions = FinancialEntry.objects.filter(
            user_id=user.pk,
            currency=normalized_currency,
            created_at__gte=start,
            created_at__lte=local_as_of,
        )
        entries = tuple(transactions.order_by('created_at', 'pk'))
        recent_transactions = tuple(transactions.order_by('-created_at', '-pk')[:10])
        return cls(
            user_id=user.pk,
            currency=normalized_currency,
            as_of=local_as_of,
            entries=entries,
            recent_transactions=recent_transactions,
            transaction_count=transactions.count(),
        )


@dataclass(frozen=True)
class TransactionTotals:
    income: Decimal
    expenses: Decimal
    savings: Decimal
    categories: dict[str, Decimal]


def shift_month(value, month_delta):
    local_value = timezone.localtime(value)
    month_index = local_value.year * 12 + local_value.month - 1 + month_delta
    year, zero_based_month = divmod(month_index, 12)
    month = zero_based_month + 1
    return datetime.combine(
        date(year, month, 1),
        time.min,
        tzinfo=local_value.tzinfo,
    )


def month_entries(dataset, month):
    month_date = month.date().replace(day=1)
    return tuple(
        entry
        for entry in dataset.entries
        if timezone.localtime(entry.created_at, dataset.as_of.tzinfo).date().replace(day=1) == month_date
    )


def month_starts(dataset, count=6):
    current_month = shift_month(dataset.as_of, 0)
    return tuple(shift_month(current_month, offset) for offset in range(1 - count, 1))


def transaction_totals(entries):
    income = ZERO
    expenses = ZERO
    savings = ZERO
    categories = {}

    for entry in entries:
        if entry.category == 'Income':
            income += entry.amount
        elif entry.category == 'Savings':
            savings += entry.amount
        else:
            expenses += entry.amount
            categories[entry.category] = categories.get(entry.category, ZERO) + entry.amount

    return TransactionTotals(
        income=income,
        expenses=expenses,
        savings=savings,
        categories=categories,
    )


def safe_percentage(numerator, denominator):
    if denominator <= ZERO:
        return ZERO
    return (numerator / denominator * ONE_HUNDRED).quantize(Decimal('0.01'))


def median_decimal(values):
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / Decimal('2')


def days_in_month(value):
    return monthrange(value.year, value.month)[1]
