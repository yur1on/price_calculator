"""Read-only, tenant-scoped supplier reconciliation for the repair React CRM."""

from datetime import date

from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, Paginator
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from finance.models import Supplier, SupplierPayment
from finance.supplier_ledger import supplier_ledger

from .models import Organization, OrganizationMember
from .stock_services import require_purchasing
from .supplier_payment_correction_services import (
    effective_supplier_payment_amount, supplier_corrections_available,
)


PAGE_SIZE = 20
OPERATION_TYPES = frozenset({"all", "receipt", "payment", "payment_correction", "return", "adjustment", "replacement", "warranty"})


def _supplier(request, supplier_pk):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_purchasing(request)
    supplier = Supplier.objects.filter(pk=supplier_pk, organization=request.organization).first()
    if supplier is None:
        raise Http404
    return supplier


def _summary(values):
    return {key: str(value) if key != "quantity" else value for key, value in values.items()}


def supplier_settlement(supplier, organization):
    """One projection of the existing ledger for both the card and list."""
    ledger = supplier_ledger(supplier, organization=organization)
    summary = ledger["summary"]
    current = summary["current"]
    return {
        "summary": _summary(summary),
        "balance": {"kind": "debt" if current > 0 else "advance" if current < 0 else "settled",
                    "amount": str(abs(current))},
        "has_activity": bool(ledger["rows"]),
    }


@never_cache
@require_GET
def detail(request, slug, supplier_pk):
    supplier = _supplier(request, supplier_pk)
    settlement = supplier_settlement(supplier, request.organization)
    return JsonResponse({
        "supplier": {
            "id": supplier.pk, "name": supplier.name,
            "contact_person": supplier.contact_person, "phone": supplier.phone,
            "messenger": supplier.messenger, "comment": supplier.comment,
            "is_active": supplier.is_active,
        },
        "summary": settlement["summary"],
        "balance": settlement["balance"],
        "can_correct_payments": (
            request.tenant.member.role == OrganizationMember.Role.OWNER
            and supplier_corrections_available()
        ),
    })


@never_cache
@require_GET
def history(request, slug, supplier_pk):
    supplier = _supplier(request, supplier_pk)
    page_raw = request.GET.get("page", "1")
    query = request.GET.get("q", "").strip()
    operation_type = request.GET.get("type", "all")
    start_raw = request.GET.get("from", "")
    end_raw = request.GET.get("to", "")
    if (len(query) > 120 or operation_type not in OPERATION_TYPES
            or len(page_raw) > 8 or not page_raw.isascii() or not page_raw.isdecimal()
            or int(page_raw) < 1 or len(start_raw) > 10 or len(end_raw) > 10):
        return JsonResponse({"error": "Неверные параметры истории."}, status=400)
    try:
        start = date.fromisoformat(start_raw) if start_raw else None
        end = date.fromisoformat(end_raw) if end_raw else None
    except ValueError:
        return JsonResponse({"error": "Неверные даты истории."}, status=400)
    if start and end and start > end:
        return JsonResponse({"error": "Начало периода позже конца."}, status=400)
    ledger = supplier_ledger(
        supplier, start=start, end=end, query=query, operation_type=operation_type,
        organization=request.organization,
    )
    paginator = Paginator(list(reversed(ledger["rows"])), PAGE_SIZE)
    try:
        page = paginator.page(int(page_raw))
    except EmptyPage:
        return JsonResponse({"error": "Страница истории не найдена."}, status=400)
    # Use the existing accounting service for the current value of each payment
    # shown on this page. Corrections and payments can appear on separate pages.
    payment_ids = {row.source_payment_id for row in page.object_list if row.source_payment_id is not None}
    payments = SupplierPayment.objects.filter(
        pk__in=payment_ids, organization=request.organization, supplier=supplier,
    ).filter(Q(receipt__isnull=True) | Q(receipt__organization=request.organization))
    corrections_available = supplier_corrections_available()
    effective_amounts = {
        payment.pk: str(effective_supplier_payment_amount(payment, organization=request.organization)
                        if corrections_available else payment.amount)
        for payment in payments
    }
    entries = [{
        "date": row.date.isoformat(), "type": row.operation_type,
        "label": row.operation_label, "document": row.document,
        "description": row.description, "device_model": row.device_model,
        "quantity": row.quantity, "unit_price": str(row.unit_price) if row.unit_price is not None else None,
        "debit": str(row.debit), "return_amount": str(row.return_amount),
        "payment": str(row.payment), "adjustment": str(row.adjustment),
        "credit_category": row.credit_category, "comment": row.comment,
        "balance": str(row.balance),
        "source_payment_id": row.source_payment_id,
        "original_payment_date": row.original_payment_date.isoformat() if row.original_payment_date else None,
        "effective_amount": effective_amounts.get(row.source_payment_id),
    } for row in page.object_list]
    return JsonResponse({
        "filters": {"q": query, "type": operation_type, "from": start_raw, "to": end_raw},
        "summary": _summary(ledger["summary"]),
        "pagination": {
            "page": page.number, "page_size": PAGE_SIZE, "total": paginator.count,
            "total_pages": paginator.num_pages, "has_next": page.has_next(),
            "has_previous": page.has_previous(),
        },
        "entries": entries,
    })
