"""Read-only tenant stock projections for the repair React CRM."""

from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, Paginator
from django.db.models import Count, Q
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from crm.models import CRMOrderPartUsage
from finance.models import PartItem, StockReceipt, Supplier, SupplierReturn

from .models import Organization
from .stock_receipt_correction_services import receipt_correction_rows, receipt_corrections_available
from .order_services import orders_visible_to_member
from .stock_services import can_receive_stock, can_view_purchase_cost, require_purchasing, require_stock_view
from .supplier_return_services import supplier_return_schema_ready


PAGE_SIZE = 20
STOCK_SORTS = {
    "newest": ("-pk",),
    "oldest": ("pk",),
    "name": ("receipt__part__name", "pk"),
    "received": ("-receipt__date", "-pk"),
}
HISTORY_KINDS = ("receipts", "usages", "returns")


def _stock_access(request):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_stock_view(request)


def _purchasing_access(request):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_purchasing(request)


def _params(request, *, sort_choices=None):
    query = request.GET.get("q", "").strip()
    page_raw = request.GET.get("page", "1")
    if (len(query) > 120 or len(page_raw) > 8 or not page_raw.isascii()
            or not page_raw.isdecimal() or int(page_raw) < 1):
        return None
    sort = request.GET.get("sort", "newest")
    if sort_choices is not None and sort not in sort_choices:
        return None
    return query, int(page_raw), sort


def _page(rows, number):
    paginator = Paginator(rows, PAGE_SIZE)
    try:
        page = paginator.page(number)
    except EmptyPage:
        return None
    return page, {
        "page": page.number, "page_size": PAGE_SIZE, "total": paginator.count,
        "total_pages": paginator.num_pages, "has_next": page.has_next(),
        "has_previous": page.has_previous(),
    }


def _bad_request():
    return JsonResponse({"error": "Неверные параметры склада."}, status=400)


def _stock_items(organization):
    rows = PartItem.objects.filter(
        receipt__organization=organization,
        receipt__supplier__organization=organization,
        receipt__part__organization=organization,
    )
    if receipt_corrections_available():
        rows = rows.filter(receipt__replacement_correction__isnull=True)
    return rows


def _order_links(request, item_ids):
    usages = CRMOrderPartUsage.objects.filter(
        part_item_id__in=item_ids, status=CRMOrderPartUsage.Status.INSTALLED,
        order__organization=request.organization,
    ).select_related("order")
    visible_ids = set(orders_visible_to_member(
        request.organization, request.user, request.tenant.member,
    ).filter(pk__in=[usage.order_id for usage in usages]).values_list("pk", flat=True))
    return {
        usage.part_item_id: {
            "number": usage.order.number,
            "react_url": reverse("tenant_crm:repair_react_order_detail", kwargs={
                "slug": request.organization.slug, "pk": usage.order_id,
            }),
        }
        for usage in usages if usage.order_id in visible_ids
    }


@never_cache
@require_GET
def stock(request, slug):
    _stock_access(request)
    parsed = _params(request, sort_choices=STOCK_SORTS)
    availability = request.GET.get("availability", "available")
    if parsed is None or availability not in {"available", "unavailable", "all"}:
        return _bad_request()
    query, number, sort = parsed
    base = _stock_items(request.organization)
    counts = dict(base.order_by().values_list("status").annotate(total=Count("pk")))
    rows = base.select_related("receipt__part", "receipt__supplier")
    if availability == "available":
        rows = rows.filter(status=PartItem.Status.IN_STOCK)
    elif availability == "unavailable":
        rows = rows.exclude(status=PartItem.Status.IN_STOCK)
    if query:
        rows = rows.filter(Q(receipt__part__name__icontains=query)
                           | Q(receipt__part__brand__icontains=query)
                           | Q(receipt__part__device_model__icontains=query))
    result = _page(rows.order_by(*STOCK_SORTS[sort]), number)
    if result is None:
        return _bad_request()
    page, pagination = result
    items = list(page.object_list)
    order_links = _order_links(request, [item.pk for item in items])
    can_see_cost = can_view_purchase_cost(request)
    data = []
    for item in items:
        row = {
            "id": item.pk, "code": item.inventory_code,
            "receipt_id": item.receipt_id,
            "part": item.receipt.part.name, "brand": item.receipt.part.brand,
            "device_model": item.receipt.part.device_model,
            "supplier": item.receipt.supplier.name if can_see_cost else "—",
            "received_at": item.receipt.date.isoformat(),
            "status": item.status, "status_label": item.get_status_display(),
            "available": item.status == PartItem.Status.IN_STOCK,
            "order": order_links.get(item.pk),
        }
        if can_see_cost:
            row["unit_cost"] = str(item.receipt.unit_cost)
        data.append(row)
    return JsonResponse({
        "query": query, "sort": sort, "availability": availability,
        "counts": {"available": counts.get(PartItem.Status.IN_STOCK, 0),
                   "unavailable": sum(value for key, value in counts.items() if key != PartItem.Status.IN_STOCK)},
        "can_see_cost": can_see_cost, "can_receive_stock": can_receive_stock(request),
        "can_return_to_supplier": can_receive_stock(request) and supplier_return_schema_ready(),
        "can_view_suppliers": request.tenant.can_manage_purchasing,
        "pagination": pagination, "items": data,
    })


@never_cache
@require_GET
def suppliers(request, slug):
    _purchasing_access(request)
    balances = request.GET.get("balances", "0")
    if balances not in {"0", "1"}:
        return _bad_request()
    parsed = _params(request)
    if parsed is None or request.GET.get("sort", "newest") != "newest":
        return _bad_request()
    query, number, _ = parsed
    rows = Supplier.objects.filter(organization=request.organization)
    if query:
        rows = rows.filter(Q(name__icontains=query) | Q(contact_person__icontains=query) | Q(phone__icontains=query))
    result = _page(rows.order_by("name", "pk"), number)
    if result is None:
        return _bad_request()
    page, pagination = result
    from .repair_supplier_api import supplier_settlement
    suppliers = []
    for row in page.object_list:
        item = {"id": row.pk, "name": row.name, "contact_person": row.contact_person,
                "phone": row.phone, "is_active": row.is_active,
                "react_url": reverse("tenant_crm:repair_react_supplier_detail", kwargs={
                    "slug": request.organization.slug, "supplier_pk": row.pk,
                })}
        if balances == "1":
            item["settlement"] = supplier_settlement(row, request.organization)
        suppliers.append(item)
    return JsonResponse({"query": query, "pagination": pagination, "suppliers": suppliers})


@never_cache
@require_GET
def history(request, slug):
    _stock_access(request)
    parsed = _params(request)
    kind = request.GET.get("kind", "receipts")
    if parsed is None or kind not in HISTORY_KINDS or request.GET.get("sort", "newest") != "newest":
        return _bad_request()
    query, number, _ = parsed
    organization = request.organization
    if kind == "receipts":
        rows = StockReceipt.objects.filter(
            organization=organization, supplier__organization=organization,
            part__organization=organization,
        ).select_related("part", "supplier")
        if query:
            rows = rows.filter(part__name__icontains=query)
        rows = rows.order_by("-date", "-pk")
    elif kind == "usages":
        rows = CRMOrderPartUsage.objects.filter(
            order__organization=organization,
            part_item__receipt__organization=organization,
            part_item__receipt__part__organization=organization,
            order_id__in=orders_visible_to_member(
                organization, request.user, request.tenant.member,
            ).values("pk"),
        ).select_related("order", "part_item__receipt__part")
        if query:
            rows = rows.filter(part_item__receipt__part__name__icontains=query)
        rows = rows.order_by("-installed_at", "-pk")
    else:
        rows = SupplierReturn.objects.filter(
            organization=organization, supplier__organization=organization,
            part_item__receipt__organization=organization,
            part_item__receipt__part__organization=organization,
        ).select_related("part_item__receipt__part", "supplier")
        if query:
            rows = rows.filter(part_item__receipt__part__name__icontains=query)
        rows = rows.order_by("-date", "-pk")
    result = _page(rows, number)
    if result is None:
        return _bad_request()
    page, pagination = result
    entries = []
    can_see_supplier = can_view_purchase_cost(request)
    correction_sources = {}
    correction_replacements = set()
    if kind == "receipts" and receipt_corrections_available():
        receipt_ids = [row.pk for row in page.object_list]
        corrections = receipt_correction_rows().filter(organization=organization).filter(
            Q(original_receipt_id__in=receipt_ids) | Q(replacement_receipt_id__in=receipt_ids),
        ).values_list("original_receipt_id", "replacement_receipt_id", "source_part_name", "source_supplier_name")
        correction_sources = {source_id: (replacement_id, part_name, supplier_name)
                              for source_id, replacement_id, part_name, supplier_name in corrections}
        correction_replacements = {entry[0] for entry in correction_sources.values()}
    visible_order_ids = set(orders_visible_to_member(
        organization, request.user, request.tenant.member,
    ).filter(pk__in=[row.order_id for row in page.object_list]).values_list("pk", flat=True)) if kind == "usages" else set()
    for row in page.object_list:
        if kind == "receipts":
            snapshot = correction_sources.get(row.pk)
            receipt_entry = {"id": row.pk, "date": row.date.isoformat(),
                             "part": snapshot[1] if snapshot else row.part.name,
                             "supplier": (snapshot[2] if snapshot else row.supplier.name) if can_see_supplier else "—",
                             "quantity": row.quantity}
            receipt_entry["correction_kind"] = ("original" if row.pk in correction_sources else
                                                "replacement" if row.pk in correction_replacements else None)
            if can_see_supplier:
                receipt_entry["unit_cost"] = str(row.unit_cost)
            entries.append(receipt_entry)
        elif kind == "usages":
            order_link = {
                "number": row.order.number,
                "react_url": reverse("tenant_crm:repair_react_order_detail", kwargs={
                    "slug": organization.slug, "pk": row.order_id,
                }),
            } if row.order_id in visible_order_ids else None
            entries.append({"date": row.installed_at.isoformat(), "part": row.part_item.receipt.part.name,
                            "code": row.part_item.inventory_code, "status": row.status,
                            "removed_at": row.removed_at.isoformat() if row.removed_at else None,
                            "order": order_link})
        else:
            entries.append({"date": row.date.isoformat(), "part": row.part_item.receipt.part.name,
                            "code": row.part_item.inventory_code,
                            "supplier": row.supplier.name if can_see_supplier else "—",
                            "status": row.status, "status_label": row.get_status_display()})
    return JsonResponse({"kind": kind, "query": query, "pagination": pagination,
                         "can_see_cost": can_see_supplier, "entries": entries})
