"""Read-only presentation of existing financial summaries; no accounting writes."""

from datetime import timedelta
from decimal import Decimal
from math import ceil

from django.db.models import Sum

from finance.models import Expense
from .finance_services import tenant_summary


def overview_context(organization, start, end):
    summary = tenant_summary(organization, start, end)
    step = max(1, ceil(((end - start).days + 1) / 12))
    buckets = []
    cursor = start
    while cursor <= end:
        stop = cursor + timedelta(days=min(step - 1, (end - cursor).days))
        values = summary if cursor == start and stop == end else tenant_summary(organization, cursor, stop)
        buckets.append({
            "label": cursor.strftime("%d.%m") if cursor == stop else f"{cursor:%d.%m}–{stop:%d.%m}",
            "start": cursor.isoformat(), "end": stop.isoformat(),
            **{key: str(values[key]) for key in ("revenue", "other_income", "expenses", "net_profit")},
        })
        if stop == end:
            break
        cursor = stop + timedelta(days=1)
    categories = list(Expense.objects.filter(
        organization=organization, category__organization=organization, date__range=(start, end),
    ).values("category__name").annotate(total=Sum("amount")).order_by("-total", "category__name"))
    for row in categories:
        row["percent"] = round(row["total"] / summary["expenses"] * 100, 1) if summary["expenses"] else Decimal("0")
    return {"summary": summary, "chart_data": buckets, "expense_categories": categories}
