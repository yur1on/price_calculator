"""Opt-in React shell, repair projections, and service-backed order actions."""

from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.contrib.staticfiles import finders
from django.middleware.csrf import get_token
from django.db.models import F, Count, Max, Q
from django.core.paginator import EmptyPage, Paginator
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from crm.models import CRMCustomerPayment, CRMDocumentSettings, CRMEvent, CRMOrder, CRMOrderPartUsage, CRMWorkItem, CRMWorkTemplate
from finance.models import Supplier
from .models import FinancialPermissionGrant, Organization, OrganizationMember, OrganizationRepairStatus, RepairTask, RepairWorkAgreement, RepairWorkLog
from .branding_views import workshop_logo_url
from .order_services import decorate_order, orders_visible_to_member, order_visible_to_member
from .client_services import clients_for_organization, client_for_organization
from .lifecycle_services import change_tenant_status, completion_warnings, saved_completion_readiness, history_for_member
from .manual_part_costs import can_record_manual_parts, manual_parts_for_order
from .repair_status_services import allowed_display_transitions
from .services import has_financial_permission
from .staff_services import approved_master, assign_master
from .work_forms import TenantWorkAddForm, TenantWorkUpdateForm
from .work_services import (
    WorkCreationConflict, add_catalog_work, delete_catalog_work, make_work_action_token,
    make_work_submission_token, require_catalog_manager, require_work_writer, update_catalog_work,
    work_block_reason,
)
from .repair_work_log_services import WorkLogConflict, add_repair_work_log, work_log_rows, work_log_schema_ready
from .repair_work_agreement_services import free_ready_without_agreement, require_current_approval
from .stock_services import can_receive_stock, receipt_hash_column_available, require_purchasing, require_stock_view
from .repair_supplier_write_api import supplier_creation_available
from .repair_supplier_payment_api import payment_operation_available
from .supplier_return_services import supplier_return_schema_ready
from .payment_services import ACCEPT_CODE, HISTORY_CODE, make_payment_operation_key, payment_history, payment_summary
from .price_services import make_final_price_operation_key, make_price_operation_key, price_block_reason
from .issue_services import issue_readiness, make_issue_operation_key
from .finance_services import require_finance


# ISSUED requires the dedicated checkout service. The lifecycle service remains
# authoritative for all other status changes.
STATUS_TARGETS = frozenset({
    CRMOrder.Status.ACCEPTED, CRMOrder.Status.DIAGNOSTIC, CRMOrder.Status.APPROVAL,
    CRMOrder.Status.WAITING_PART, CRMOrder.Status.REPAIR,
    CRMOrder.Status.READY, CRMOrder.Status.CANCELED,
})


def _repair_context(request):
    """Use the tenant selected by middleware, never organization/role from the client."""
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    member = request.tenant.member
    role = member.role
    if role not in OrganizationMember.Role.values:
        raise PermissionDenied

    owner = role == OrganizationMember.Role.OWNER
    admin = role == OrganizationMember.Role.ADMIN
    master = role == OrganizationMember.Role.MASTER

    def grant(code):
        return (owner or admin) and has_financial_permission(member=member, code=code)

    active_master = False
    if master:
        try:
            approved_master(request.organization, request.user, member)
        except PermissionDenied:
            pass
        else:
            active_master = True

    from accounts.access import is_tehsfera_admin
    legacy_planning = request.organization.slug == "tehsfera" and (owner or admin or active_master) and (
        is_tehsfera_admin(request.user) or request.user.has_perm("crm.access_crm"))
    codes = FinancialPermissionGrant.Code
    sections = {
        "overview": True,
        "orders": owner or admin or active_master,
        "clients": owner or admin or active_master,
        "services": grant(codes.MANAGE_SERVICE_CATALOG),
        "stock": owner or grant(codes.MANAGE_PURCHASING) or active_master,
        "suppliers": owner or grant(codes.MANAGE_PURCHASING),
        "analytics": grant(codes.VIEW_FINANCE),
        "finance": grant(codes.VIEW_FINANCE) or grant(codes.MANAGE_INCOME_EXPENSE),
        "payroll": grant(codes.VIEW_ALL_PAYROLL) or grant(codes.MANAGE_PAYROLL) or grant(codes.MANAGE_INCOME_EXPENSE) or (master and active_master),
        "staff": owner or grant(codes.MANAGE_WORKSHOP_SETTINGS),
        "settings": grant(codes.MANAGE_WORKSHOP_SETTINGS),
    }
    return {
        "organization": {
            "name": request.organization.name, "slug": request.organization.slug,
            "logo_url": workshop_logo_url(request.organization),
        },
        "role": {"code": role, "label": member.get_role_display()},
        "sections": sections,
        "planning_links": ([
            {"title": "Записи на ремонт", "url": reverse("tenant_crm:repair_react_appointments", kwargs={"slug": request.organization.slug}), "kind": "appointments"},
            {"title": "Загрузка мастерской", "url": reverse("tenant_crm:repair_react_capacity", kwargs={"slug": request.organization.slug}), "kind": "capacity"},
        ] if legacy_planning else []),
        "finance_mode": "overview" if grant(codes.VIEW_FINANCE) else "entries" if grant(codes.MANAGE_INCOME_EXPENSE) else "none",
        "payroll_mode": "full" if grant(codes.VIEW_ALL_PAYROLL) or grant(codes.MANAGE_PAYROLL) else "distributed" if grant(codes.MANAGE_INCOME_EXPENSE) else "none",
        "can_view_distributions": grant(codes.VIEW_FINANCE) or grant(codes.MANAGE_INCOME_EXPENSE),
    }


@never_cache
@require_GET
def context(request, slug):
    return JsonResponse(_repair_context(request))


@never_cache
@require_GET
def dashboard(request, slug):
    _repair_context(request)
    query = request.GET.get("q", "").strip()
    assignee = request.GET.get("assignee", "")
    if len(query) > 160:
        return JsonResponse({"error": "Поисковый запрос слишком длинный."}, status=400)
    if assignee and (not assignee.isascii() or not assignee.isdecimal() or len(assignee) > 18 or int(assignee) < 1):
        return JsonResponse({"error": "Неизвестный исполнитель."}, status=400)
    rows = orders_visible_to_member(request.organization, request.user, request.tenant.member, query)
    kind = request.GET.get("kind", "all")
    if kind not in ("all", "normal", "quick"):
        return JsonResponse({"error": "Неизвестный тип ремонта."}, status=400)
    if kind != "all":
        rows = rows.filter(is_quick=kind == "quick")
    if assignee:
        rows = rows.filter(employee_id=int(assignee))
    try:
        zone = ZoneInfo(request.organization.time_zone)
    except ZoneInfoNotFoundError:
        zone = timezone.get_default_timezone()
    today = timezone.localtime(timezone.now(), zone).date()
    start = datetime.combine(today, time.min, tzinfo=zone)
    end = datetime.combine(today + timedelta(days=1), time.min, tzinfo=zone)
    in_progress = (
        CRMOrder.Status.DIAGNOSTIC, CRMOrder.Status.APPROVAL,
        CRMOrder.Status.WAITING_PART, CRMOrder.Status.REPAIR,
    )
    counts = rows.order_by().aggregate(
        all=Count("id"),
        active=Count("id", filter=~Q(status__in=(CRMOrder.Status.ISSUED, CRMOrder.Status.CANCELED))),
        working=Count("id", filter=Q(status__in=in_progress)),
        new=Count("id", filter=Q(status=CRMOrder.Status.ACCEPTED)),
        in_progress=Count("id", filter=Q(status__in=in_progress)),
        ready=Count("id", filter=Q(status=CRMOrder.Status.READY)),
        issued=Count("id", filter=Q(status=CRMOrder.Status.ISSUED)),
        issued_today=Count("id", filter=Q(issued_at__gte=start, issued_at__lt=end)),
    )
    status_labels = dict(CRMOrder.Status.choices)
    system_display = {code: (name, color) for code, name, color in OrganizationRepairStatus.objects.filter(
        organization=request.organization, is_system=True,
    ).values_list("system_state", "name", "color")}
    recent = []
    for row in rows[:8]:
        order = decorate_order(row)
        recent.append({
            "id": order["id"],
            "number": order["number"],
            "client": order["quick_service_name"] if order["is_quick"] else order["client__name"],
            "device": order["device_name"], "is_quick": order["is_quick"],
            "issue_description": order["issue_description"],
            "assignee": order["employee__name"],
            "status": order["status"],
            "status_label": order["status_label"] if order["workflow_status_id"] else system_display.get(
                order["status"], (status_labels.get(order["status"], order["status"]), None),
            )[0],
            "status_color": order["status_color"] or system_display.get(order["status"], (None, None))[1],
            "accepted_at": timezone.localtime(order["accepted_at"], zone).isoformat(),
            "url": reverse("tenant_crm:repair_react_order_detail", kwargs={"slug": slug, "pk": order["id"]}),
            "react_url": reverse("tenant_crm:repair_react_order_detail", kwargs={"slug": slug, "pk": order["id"]}),
        })
    return JsonResponse({
        "timezone": str(zone),
        "today": today.isoformat(),
        "counts": counts,
        "recent_orders": recent,
    })


@never_cache
@require_GET
def orders(request, slug):
    _repair_context(request)
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    view = request.GET.get("view", "all")
    assignee = request.GET.get("assignee", "")
    sort = request.GET.get("sort", "newest")
    repair_kind = request.GET.get("kind", "all")
    if repair_kind not in ("all", "normal", "quick"):
        return JsonResponse({"error": "Неизвестный тип ремонта."}, status=400)
    page_text = request.GET.get("page", "1")
    if len(query) > 160:
        return JsonResponse({"error": "Поисковый запрос слишком длинный."}, status=400)
    if status and status not in CRMOrder.Status.values:
        return JsonResponse({"error": "Неизвестный статус заказа."}, status=400)
    if view not in ("all", "accepted", "working", "ready", "issued", "annulled"):
        return JsonResponse({"error": "Неизвестное представление заказов."}, status=400)
    if assignee and (not assignee.isascii() or not assignee.isdecimal() or len(assignee) > 18 or int(assignee) < 1):
        return JsonResponse({"error": "Неизвестный исполнитель."}, status=400)
    if sort not in ("newest", "oldest"):
        return JsonResponse({"error": "Неизвестный порядок сортировки."}, status=400)
    if not page_text.isascii() or not page_text.isdecimal() or len(page_text) > 8 or int(page_text) < 1:
        return JsonResponse({"error": "Неверный номер страницы."}, status=400)
    rows = orders_visible_to_member(request.organization, request.user, request.tenant.member, query, include_annulled=view == "annulled")
    if repair_kind != "all":
        rows = rows.filter(is_quick=repair_kind == "quick")
    if view == "annulled":
        rows = rows.filter(annulment__isnull=False)
    assignee_source = rows if not query else orders_visible_to_member(
        request.organization, request.user, request.tenant.member,
    )
    assignees = list(assignee_source.exclude(employee_id__isnull=True).values(
        "employee_id", "employee__name",
    ).order_by("employee__name", "employee_id").distinct())
    if view == "accepted":
        rows = rows.filter(status=CRMOrder.Status.ACCEPTED)
    elif view == "working":
        rows = rows.filter(status__in=(CRMOrder.Status.DIAGNOSTIC, CRMOrder.Status.APPROVAL,
                                       CRMOrder.Status.WAITING_PART, CRMOrder.Status.REPAIR))
    elif view == "ready":
        rows = rows.filter(status=CRMOrder.Status.READY)
    elif view == "issued":
        rows = rows.filter(status=CRMOrder.Status.ISSUED)
    if status:
        rows = rows.filter(status=status)
    if assignee:
        rows = rows.filter(employee_id=int(assignee))
    if sort == "oldest":
        rows = rows.order_by("accepted_at", "id")
    page = Paginator(rows, 20)
    try:
        result = page.page(int(page_text))
    except EmptyPage:
        return JsonResponse({"error": "Страница не найдена."}, status=400)
    try:
        zone = ZoneInfo(request.organization.time_zone)
    except ZoneInfoNotFoundError:
        zone = timezone.get_default_timezone()
    page_rows = list(result.object_list)
    system_display = {code: (name, color) for code, name, color in OrganizationRepairStatus.objects.filter(
        organization=request.organization, is_system=True,
    ).values_list("system_state", "name", "color")}
    items = []
    for raw in page_rows:
        row = decorate_order(raw)
        choices = _order_status_choices(request.organization, row, request.tenant.member, with_color=True)
        items.append({
            "id": row["id"], "number": row["number"],
            "accepted_at": timezone.localtime(row["accepted_at"], zone).isoformat(),
            "client": row["quick_service_name"] if row["is_quick"] else row["client__name"], "device": row["device_name"], "is_quick": row["is_quick"],
            "issue_description": row["issue_description"],
            "status": row["status"],
            "status_label": row["status_label"] if row["workflow_status_id"] else system_display.get(
                row["status"], (row["status_label"], None),
            )[0],
            "status_color": row["status_color"] or system_display.get(row["status"], (None, None))[1],
            "workflow_revision": row["workflow_revision"],
            "status_action_url": reverse("tenant_crm:repair_react_order_status_api", kwargs={"slug": slug, "pk": row["id"]}),
            "allowed_statuses": choices,
            "assignee": row["employee__name"], "assignee_id": row["employee_id"],
            "url": reverse("tenant_crm:repair_react_order_detail", kwargs={"slug": slug, "pk": row["id"]}),
            "react_url": reverse("tenant_crm:repair_react_order_detail", kwargs={"slug": slug, "pk": row["id"]}),
        })
    return JsonResponse({
        "timezone": str(zone),
        "filters": {"q": query, "status": status, "view": view, "assignee": assignee, "sort": sort, "kind": repair_kind},
        "statuses": [{"value": value, "label": label} for value, label in CRMOrder.Status.choices],
        "assignees": [{"id": item["employee_id"], "name": item["employee__name"]} for item in assignees],
        "pagination": {
            "page": result.number, "page_size": 20, "total": page.count,
            "total_pages": page.num_pages, "has_next": result.has_next(), "has_previous": result.has_previous(),
        },
        "can_create": request.tenant.role in (OrganizationMember.Role.OWNER, OrganizationMember.Role.ADMIN, OrganizationMember.Role.MASTER),
        "can_quick_create": request.tenant.role in (OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER),
        "orders": items,
    })


def _order_status_choices(organization, order, member, *, with_color=False):
    return [
        {"value": target.system_state, "label": target.name,
         **({"workflow_status_id": str(target.pk)} if not target.is_system else {}),
         **({"color": target.color} if with_color else {})}
        for target in allowed_display_transitions(organization, order)
        if target.system_state in STATUS_TARGETS
        and (target.system_state == order["status"] or target.system_state in dict(order["allowed_statuses"]))
    ]


def _require_client_reader(request):
    if not _repair_context(request)["sections"]["clients"]:
        raise PermissionDenied


def _client_page(request):
    page_text = request.GET.get("page", "1")
    if not page_text.isascii() or not page_text.isdecimal() or len(page_text) > 8 or int(page_text) < 1:
        return None
    return int(page_text)


@never_cache
@require_http_methods(["GET", "POST"])
def clients(request, slug):
    if request.method == "POST":
        from .repair_client_api import create_client
        return create_client(request, slug)
    _require_client_reader(request)
    query = request.GET.get("q", "").strip()
    number = _client_page(request)
    if len(query) > 160 or number is None:
        return JsonResponse({"error": "Неверные параметры поиска."}, status=400)
    # The tenant service owns filtering; creation date is the stable available
    # ordering even for clients without any repairs yet.
    paginator = Paginator(
        clients_for_organization(request.organization, query).order_by("-created_at", "-pk"), 20,
    )
    try:
        page = paginator.page(number)
    except EmptyPage:
        return JsonResponse({"error": "Страница не найдена."}, status=400)
    ids = [client.pk for client in page.object_list]
    visits = {
        row["client_id"]: row for row in orders_visible_to_member(
            request.organization, request.user, request.tenant.member,
        ).filter(client_id__in=ids).order_by().values("client_id").annotate(
            repairs=Count("id"), latest=Max("accepted_at"),
        )
    }
    try:
        zone = ZoneInfo(request.organization.time_zone)
    except ZoneInfoNotFoundError:
        zone = timezone.get_default_timezone()
    return JsonResponse({
        "query": query,
        "timezone": str(zone),
        "pagination": {"page": page.number, "page_size": 20, "total": paginator.count,
                       "total_pages": paginator.num_pages, "has_next": page.has_next(),
                       "has_previous": page.has_previous()},
        "clients": [{"id": client.pk, "name": client.name, "phone": client.phone,
                     "repairs_count": visits.get(client.pk, {}).get("repairs", 0),
                     "last_visit": visits.get(client.pk, {}).get("latest"),
                     "react_url": reverse("tenant_crm:repair_react_client_detail", kwargs={"slug": slug, "client_pk": client.pk})}
                    for client in page.object_list],
    })


@never_cache
@require_http_methods(["GET", "POST"])
def client_detail(request, slug, client_pk):
    if request.method == "POST":
        from .repair_client_api import update_client
        return update_client(request, slug, client_pk)
    _require_client_reader(request)
    client = client_for_organization(request.organization, client_pk)
    number = _client_page(request)
    if number is None:
        return JsonResponse({"error": "Неверный номер страницы."}, status=400)
    orders_page = Paginator(orders_visible_to_member(
        request.organization, request.user, request.tenant.member,
    ).filter(client_id=client.pk), 20)
    try:
        page = orders_page.page(number)
    except EmptyPage:
        return JsonResponse({"error": "Страница не найдена."}, status=400)
    try:
        zone = ZoneInfo(request.organization.time_zone)
    except ZoneInfoNotFoundError:
        zone = timezone.get_default_timezone()
    return JsonResponse({
        "id": client.pk, "name": client.name, "phone": client.phone,
        "additional_phone": client.additional_phone, "email": client.email, "source": client.source,
        "city": client.city, "note": client.note,
        "timezone": str(zone),
        "devices": [{"id": device.pk, "name": device.display_name,
                     "device_type": device.device_type, "serial_number": device.serial_number}
                    for device in client.devices.all()],
        "pagination": {"page": page.number, "page_size": 20, "total": orders_page.count,
                       "total_pages": orders_page.num_pages, "has_next": page.has_next(),
                       "has_previous": page.has_previous()},
        "orders": [{"id": raw["id"], "number": raw["number"],
                    "device": decorate_order(raw)["device_name"],
                    "issue_description": raw["issue_description"],
                    "status": raw["status"],
                    "status_label": dict(CRMOrder.Status.choices).get(raw["status"], raw["status"]),
                    "accepted_at": timezone.localtime(raw["accepted_at"], zone).isoformat(),
                    "react_url": reverse("tenant_crm:repair_react_order_detail", kwargs={"slug": slug, "pk": raw["id"]})}
                   for raw in page.object_list],
    })


@never_cache
@require_GET
def order_detail(request, slug, pk):
    _repair_context(request)
    member = request.tenant.member
    order = order_visible_to_member(request.organization, request.user, member, pk)
    annulled = CRMOrder.objects.filter(pk=pk, annulment__isnull=False).exists()
    master_can_write = not annulled
    try:
        zone = ZoneInfo(request.organization.time_zone)
    except ZoneInfoNotFoundError:
        zone = timezone.get_default_timezone()

    can_view_work_details = member.role in (OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER) or (
        member.role == OrganizationMember.Role.ADMIN and has_financial_permission(
            member=member, code=FinancialPermissionGrant.Code.MANAGE_SERVICE_CATALOG,
        )
    )
    can_view_parts = member.role in (OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER) or request.tenant.can_manage_purchasing
    work_items = list(CRMWorkItem.objects.filter(
        order_id=pk, order__organization=request.organization,
    ).only("id", "name", "quantity", "unit_price", "comment")) if can_view_work_details else []
    can_manage_price = member.role in (OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER) or (
        member.role == OrganizationMember.Role.ADMIN and has_financial_permission(
            member=member, code=FinancialPermissionGrant.Code.MANAGE_AGREED_PRICE,
        )
    )
    can_view_final_price = can_manage_price or (
        member.role == OrganizationMember.Role.ADMIN and (
            has_financial_permission(member=member, code=FinancialPermissionGrant.Code.ISSUE_REPAIR)
        )
    )
    can_accept_payment = member.role in (OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER) or (
        member.role == OrganizationMember.Role.ADMIN and has_financial_permission(
            member=member, code=ACCEPT_CODE,
        )
    )
    can_view_payment_history = member.role in (OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER) or (
        member.role == OrganizationMember.Role.ADMIN and has_financial_permission(
            member=member, code=HISTORY_CODE,
        )
    )
    can_issue_repair = member.role in (OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER) or (
        member.role == OrganizationMember.Role.ADMIN and has_financial_permission(
            member=member, code=FinancialPermissionGrant.Code.ISSUE_REPAIR,
        )
    )
    pricing_order = CRMOrder.objects.get(pk=pk, organization=request.organization) if can_view_final_price else None
    work_total_order = pricing_order or (
        CRMOrder.objects.get(pk=pk, organization=request.organization) if can_view_work_details else None
    )
    blocked_work_reason = work_block_reason(work_total_order) if can_view_work_details else ""
    can_add_work = can_view_work_details and master_can_write and not blocked_work_reason
    work_log_available = work_log_schema_ready() and can_view_work_details and master_can_write
    work_logs = list(work_log_rows(
        organization=request.organization, user=request.user, member=member, order_id=pk,
    )) if work_log_available else []
    linked_tasks = set(RepairTask.objects.filter(organization=request.organization, order_id=pk,
                                                price_item_id__isnull=False).values_list("price_item_id", flat=True)) if can_add_work else set()
    linked_logs = set(RepairWorkLog.objects.filter(organization=request.organization, order_id=pk,
                                                  price_item_id__isnull=False).values_list("price_item_id", flat=True)) if can_add_work and work_log_schema_ready() else set()
    works = [{
        "id": item.pk, "name": item.name, "quantity": str(item.quantity),
        "unit_price": str(item.unit_price), "total": str(item.total), "comment": item.comment,
        "actions": {
            "update": {"url": reverse("tenant_crm:repair_react_work_update_api", kwargs={"slug": slug, "pk": pk, "work_pk": item.pk}),
                       "token": make_work_action_token(organization=request.organization, order_id=pk, work=item, action="update")},
            "delete": {"url": reverse("tenant_crm:repair_react_work_delete_api", kwargs={"slug": slug, "pk": pk, "work_pk": item.pk}),
                       "token": make_work_action_token(organization=request.organization, order_id=pk, work=item, action="delete"),
                       "blocked_reason": "Работа связана с задачей или фактическим результатом; сохраните историю и оформите корректировку отдельно."
                       if item.pk in linked_tasks or item.pk in linked_logs else ""},
        } if can_add_work else None,
    } for item in work_items] if can_view_work_details else [{"name": name} for name in order["work_names"]]
    work_templates = list(CRMWorkTemplate.objects.filter(
        organization=request.organization, is_active=True,
    ).order_by("sort_order", "name", "pk").values("id", "name", "default_price")) if can_add_work else []
    parts = list(CRMOrderPartUsage.objects.filter(
        order_id=pk, order__organization=request.organization,
        status=CRMOrderPartUsage.Status.INSTALLED,
        part_item__receipt__organization=request.organization,
    ).values("part_item__receipt__part__name").annotate(quantity=Count("id")).order_by("part_item__receipt__part__name")) if can_view_parts else []
    if member.role == OrganizationMember.Role.OWNER:
        member_users = OrganizationMember.objects.filter(organization=request.organization).values("user_id")
        events = CRMEvent.objects.filter(
            order_id=pk, order__organization=request.organization,
            event_type__in=((CRMEvent.Type.CREATED, CRMEvent.Type.PRICE, CRMEvent.Type.PART, CRMEvent.Type.PAYMENT, CRMEvent.Type.STATUS) if order["is_quick"] else (CRMEvent.Type.STATUS, CRMEvent.Type.ISSUE, CRMEvent.Type.EMPLOYEE, CRMEvent.Type.WORK)),
        ).filter(Q(author__isnull=True) | Q(author_id__in=member_users)).select_related("author").order_by("-created_at", "-pk")[:100]
    else:
        events = history_for_member(request.organization, request.user, member, pk).select_related("author").order_by("-created_at", "-pk")[:100]
    if order["is_quick"] and member.role == OrganizationMember.Role.MASTER:
        events = CRMEvent.objects.filter(order_id=pk, order__organization=request.organization,
            event_type__in=(CRMEvent.Type.CREATED, CRMEvent.Type.STATUS, CRMEvent.Type.ISSUE)
        ).select_related("author").order_by("-created_at", "-pk")[:100]
    allowed_statuses = [] if annulled else _order_status_choices(request.organization, order, member)
    unfinished_tasks, completion_warning_rows = completion_warnings(
        CRMOrder.objects.get(pk=pk, organization=request.organization)
    )
    completion_state = saved_completion_readiness(CRMOrder.objects.get(pk=pk, organization=request.organization))
    from .document_services import effective_document_contacts, require_document_printer
    try:
        require_document_printer(organization=request.organization, user=request.user, member=member)
        can_print_documents = True
    except PermissionDenied:
        can_print_documents = False
    document_settings = CRMDocumentSettings.for_organization(request.organization)
    document_contacts = effective_document_contacts(document_settings, request.organization) if document_settings else {}
    documents_configured = bool(document_settings) or request.organization.slug == "tehsfera"
    can_assign = member.role == OrganizationMember.Role.OWNER and not CRMOrder.objects.filter(
        pk=pk, organization=request.organization,
    ).filter(Q(finance_repair__isnull=False) | Q(status=CRMOrder.Status.ISSUED)).exists() and not CRMOrderPartUsage.objects.filter(
        order_id=pk, order__organization=request.organization,
    ).exists()
    candidates = OrganizationMember.objects.filter(
        organization=request.organization, status=OrganizationMember.Status.APPROVED,
        role__in=(OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER), user__is_active=True,
        must_change_password=False,
    ).filter(
        Q(role=OrganizationMember.Role.OWNER, employee__isnull=True)
        | (Q(employee__organization=request.organization, employee__is_active=True) & (Q(employee__user__isnull=True) | Q(employee__user_id=F("user_id"))))
    ).select_related("employee", "user").order_by("role", "user__email") if can_assign else ()
    assignment_options = [{
        "member_id": row.pk,
        "label": f"Владелец — {row.user.get_full_name() or row.user.email}" if row.role == OrganizationMember.Role.OWNER else row.employee.name,
        "employee_id": row.employee_id,
    } for row in candidates]
    def local_iso(value):
        return timezone.localtime(value, zone).isoformat() if value else None
    summary = payment_summary(
        organization=request.organization, user=request.user, member=member, order_id=pk,
        code=HISTORY_CODE if can_view_payment_history else ACCEPT_CODE,
    ) if (can_accept_payment or can_view_payment_history) else None
    payment_rows = payment_history(
        organization=request.organization, user=request.user, member=member, order_id=pk,
    ).order_by("-received_at", "-pk") if can_view_payment_history else ()
    agreed_block = price_block_reason(pricing_order) if can_manage_price and pricing_order else ""
    can_change_agreed = can_manage_price and not agreed_block
    can_confirm_final = bool(
        can_manage_price and pricing_order and pricing_order.final_price is None
        and pricing_order.status not in (CRMOrder.Status.ISSUED, CRMOrder.Status.CANCELED)
        and not (pricing_order.finance_repair_id and pricing_order.finance_repair.payroll_snapshots.exists())
    )
    agreement_approved = False
    from .work_services import is_new_repair_order
    if pricing_order and pricing_order.work_policy_version == 2 and not is_new_repair_order(pricing_order):
        try:
            require_current_approval(pricing_order)
            agreement_approved = True
        except ValidationError:
            pass
        can_confirm_final = can_confirm_final and (
            agreement_approved
            or (not pricing_order.paid_amount and not CRMCustomerPayment.objects.filter(
                organization=request.organization, order=pricing_order,
            ).exists() and not RepairWorkAgreement.objects.filter(
                organization=request.organization, order=pricing_order,
            ).exists())
            or free_ready_without_agreement(pricing_order)
            or (
                pricing_order.agreed_price == 0
                and CRMOrder.Status.READY in pricing_order.allowed_next_statuses
                and not CRMWorkItem.objects.filter(order=pricing_order, unit_price__gt=0).exists()
                and not RepairWorkAgreement.objects.filter(organization=request.organization, order=pricing_order).exists()
                and any(entry.author_id == request.user.pk for entry in work_logs)
            )
        )
    can_pay = bool(
        can_accept_payment and summary and summary["final_confirmed"] and summary["reconciled"]
        and summary["remaining"] > 0 and not annulled and (order["status"] not in (CRMOrder.Status.ISSUED, CRMOrder.Status.CANCELED) or order["is_quick"])
    )
    readiness = issue_readiness(
        organization=request.organization, user=request.user, member=member, order_id=pk,
    ) if can_issue_repair and not annulled else None
    can_issue = bool(readiness and readiness["can_issue"])
    can_open_issue = bool(readiness and order["status"] == CRMOrder.Status.READY)
    completion_event = CRMEvent.objects.filter(
        order_id=pk, order__organization=request.organization,
        event_type=CRMEvent.Type.STATUS,
        workflow_to_system=CRMOrder.Status.READY,
        description__startswith="Ремонт завершён. Результат: ",
    ).select_related("author").order_by("-created_at", "-pk").first()
    completion_prefix = "Ремонт завершён. Результат: "
    completion_result = (
        completion_event.description[len(completion_prefix):].split(
            ". Причина незавершённых задач:", 1,
        )[0] if completion_event else None
    )
    return JsonResponse({
        "id": order["id"], "number": order["number"], "status": order["status"],
        "is_quick": order["is_quick"], "quick_service_name": order["quick_service_name"], "internal_note": order["internal_note"] if order["is_quick"] else "",
        "work_policy_version": CRMOrder.objects.filter(pk=pk, organization=request.organization).values_list("work_policy_version", flat=True).get(),
        "task_api_url": reverse("tenant_crm:repair_react_tasks_api", kwargs={"slug": slug, "pk": pk}),
        "agreement_api_url": reverse("tenant_crm:repair_react_work_agreement_api", kwargs={"slug": slug, "pk": pk}),
        "task_can_manage": can_view_work_details and master_can_write,
        "workflow_revision": order["workflow_revision"],
        "status_label": order["status_label"], "timezone": str(zone),
        "accepted_at": local_iso(order["accepted_at"]),
        "ready_at": local_iso(order["ready_at"]), "issued_at": local_iso(order["issued_at"]),
        "warranty_days": order["warranty_days"],
        "warranty_url": reverse("tenant_crm:warranty", kwargs={"slug": slug, "pk": pk})
        if order["status"] == CRMOrder.Status.ISSUED and (can_issue_repair or can_print_documents) and documents_configured and not order["is_quick"] else None,
        "document_urls": {"receipt": reverse("tenant_crm:receipt", kwargs={"slug": slug, "pk": pk}) if can_print_documents and documents_configured and not order["is_quick"] else None,
                          "act": reverse("tenant_crm:act", kwargs={"slug": slug, "pk": pk}) if can_print_documents and documents_configured and not order["is_quick"] else None},
        "document_unavailable_reason": "Заполните реквизиты мастерской" if can_print_documents and not documents_configured else "Нет права печати",
        "warranty_unavailable_reason": "Заполните реквизиты мастерской" if (can_print_documents or can_issue_repair) and not documents_configured else "Нет права печати",
        "client": {"name": order["client__name"], "phone": order["client__phone"],
                   "react_url": reverse("tenant_crm:repair_react_client_detail", kwargs={"slug": slug, "client_pk": order["client_id"]})
                   if order["client_id"] and member.role in (OrganizationMember.Role.OWNER, OrganizationMember.Role.ADMIN, OrganizationMember.Role.MASTER) else None},
        "device": {"name": order["device_name"], "type": order["device__device_type"],
                   "brand": order["device__brand"], "model": order["device__model"],
                   "serial_number": order["device__serial_number"], "imei": order["device__imei"]},
        "issue_description": order["issue_description"], "assignee": order["employee__name"],
        "works": works, "work_details_visible": can_view_work_details,
        "work_log": [{"id": entry.pk, "description": entry.description,
                      "task_id": entry.task_id, "price_item_id": entry.price_item_id,
                      "author": entry.author.get_full_name() or entry.author.get_username(),
                      "mine": entry.author_id == request.user.pk,
                      "created_at": local_iso(entry.created_at)} for entry in work_logs],
        "completion_result": {
            "description": completion_result,
            "author": (completion_event.author.get_full_name() or completion_event.author.get_username())
            if completion_event and completion_event.author else None,
            "created_at": local_iso(completion_event.created_at),
        } if completion_event else None,
        "pricing": {
            "currency": "BYN",
            "works_total": str(work_total_order.works_total) if work_total_order else None,
            "agreed_price": str(pricing_order.agreed_price) if pricing_order else None,
            "initial_price": str(pricing_order.initial_price) if pricing_order and pricing_order.initial_price is not None else None,
            "final_price": str(pricing_order.final_price) if pricing_order and pricing_order.final_price is not None else None,
            "amount_due": str(pricing_order.amount_due) if pricing_order else None,
            "final_price_visible": can_view_final_price,
            "work_agreement_approved": agreement_approved,
        },
        "payment": {
            "due": str(summary["due"]), "paid": str(summary["paid"]),
            "remaining": str(summary["remaining"]), "reconciled": summary["reconciled"],
            "overpayment": str(summary["overpayment"]),
            "history": [{"id": row.pk, "amount": str(row.amount),
                         "method": row.get_payment_method_display(), "comment": row.comment,
                         "received_at": local_iso(row.received_at)} for row in payment_rows] if can_view_payment_history else None,
        } if summary else None,
        "parts": [{"name": item["part_item__receipt__part__name"], "quantity": item["quantity"]} for item in parts],
        "parts_visible": can_view_parts,
        "manual_parts": manual_parts_for_order(pk, request.organization) if can_view_parts else [],
        "can_record_manual_parts": can_manage_price and master_can_write and can_record_manual_parts(request.organization, member),
        "parts_api_url": reverse("tenant_crm:repair_react_order_parts_api", kwargs={"slug": slug, "pk": pk}) if can_view_parts else None,
        "history": [{"type": event.event_type, "description": event.description,
                     "old_value": "" if event.event_type == CRMEvent.Type.WORK and not event.operation_key else event.old_value,
                     "new_value": "" if event.event_type == CRMEvent.Type.WORK and not event.operation_key else event.new_value,
                     "workflow_from_status_id": str(event.workflow_from_status_id) if event.workflow_from_status_id else None,
                     "workflow_to_status_id": str(event.workflow_to_status_id) if event.workflow_to_status_id else None,
                     "workflow_from_system": event.workflow_from_system,
                     "workflow_to_system": event.workflow_to_system,
                     "workflow_from_name": event.workflow_from_name,
                     "workflow_to_name": event.workflow_to_name,
                     "author": (event.author.get_full_name() or event.author.get_username()) if event.author else None,
                     "created_at": local_iso(event.created_at)} for event in events],
        "actions": {
            "issue": {"can_open": can_open_issue, "can_issue": can_issue,
                      "token": make_issue_operation_key(organization=request.organization, order_id=pk) if can_open_issue else None,
                      "due": str(readiness["due"]) if can_open_issue else None,
                      "paid": str(readiness["paid"]) if can_open_issue else None,
                      "remaining": str(readiness["remaining"]) if can_open_issue else None,
                      "final_confirmed": readiness["final_confirmed"] if can_open_issue else False,
                      "reconciled": readiness["reconciled"] if can_open_issue else False,
                      "performer_assigned": readiness["performer_assigned"] if can_open_issue else False,
                      "url": reverse("tenant_crm:repair_react_order_issue_api", kwargs={"slug": slug, "pk": pk}) if can_open_issue else None},
            "agreed_price": {"can_change": can_change_agreed, "blocked_reason": agreed_block,
                             "expected_price": str(pricing_order.agreed_price) if can_change_agreed else None,
                             "token": make_price_operation_key(organization=request.organization, order_id=pk) if can_change_agreed else None,
                             "url": reverse("tenant_crm:repair_react_order_agreed_price_api", kwargs={"slug": slug, "pk": pk}) if can_manage_price else None},
            "final_price": {"can_confirm": can_confirm_final,
                            "advance_agreed": str(pricing_order.agreed_price)
                            if can_manage_price and pricing_order.paid_amount > 0 else None,
                            "expected_agreed": str(pricing_order.agreed_price) if can_confirm_final else None,
                            "token": make_final_price_operation_key(organization=request.organization, order_id=pk) if can_confirm_final else None,
                            "url": reverse("tenant_crm:repair_react_order_final_price_api", kwargs={"slug": slug, "pk": pk}) if can_manage_price else None,
                            "completion_url": reverse("tenant_crm:repair_react_order_complete_api", kwargs={"slug": slug, "pk": pk}) if can_manage_price else None},
            "payment": {"can_accept": can_pay,
                        "token": make_payment_operation_key(organization=request.organization, order_id=pk) if can_pay else None,
                        "methods": [{"value": value, "label": label} for value, label in CRMCustomerPayment.Method.choices] if can_accept_payment else [],
                        "url": reverse("tenant_crm:repair_react_order_payment_api", kwargs={"slug": slug, "pk": pk}) if can_accept_payment else None},
            "work_add": {"can_add": can_add_work, "blocked_reason": blocked_work_reason if can_view_work_details else None,
                         "url": reverse("tenant_crm:repair_react_work_add_api", kwargs={"slug": slug, "pk": pk}),
                         "token": make_work_submission_token(organization=request.organization, order_id=pk) if can_add_work else None,
                         "templates": [{"id": item["id"], "name": item["name"], "default_price": str(item["default_price"])} for item in work_templates]},
            "work_log": {"can_view": work_log_available,
                         "can_add": work_log_available and order["status"] not in (CRMOrder.Status.ISSUED, CRMOrder.Status.CANCELED),
                         "url": reverse("tenant_crm:repair_react_work_log_api", kwargs={"slug": slug, "pk": pk}) if work_log_available else None},
            "status": {"can_change": bool(allowed_statuses), "allowed": allowed_statuses,
                       "completion": {"unfinished_tasks": unfinished_tasks, "warnings": completion_warning_rows,
                                      "has_work": completion_state["has_work"], "has_final_price": completion_state["has_final_price"],
                                      "saved_result": completion_state["result"] if can_view_work_details and master_can_write else "",
                                      "can_direct": completion_state["can_direct"] and master_can_write,
                                      "blocked_reason": completion_state["blocked_reason"]},
                       "url": reverse("tenant_crm:repair_react_order_status_api", kwargs={"slug": slug, "pk": pk})},
            "assignment": {"can_change": can_assign, "options": assignment_options,
                           "current_member_id": next((item["member_id"] for item in assignment_options if order["employee_id"] is not None and item["employee_id"] == order["employee_id"]), None),
                           "url": reverse("tenant_crm:repair_react_order_assign_api", kwargs={"slug": slug, "pk": pk})},
        },
        "annulled": annulled,
        "annul_url": reverse("tenant_crm:order_annul", kwargs={"slug": slug, "pk": pk}) if member.role == OrganizationMember.Role.OWNER and not annulled else None,
        "django_url": reverse("tenant_crm:order_edit", kwargs={"slug": slug, "pk": pk})
        if master_can_write and order["status"] != CRMOrder.Status.CANCELED else None,
    })


def _work_log_json(entry, user_id):
    row = {"id": entry.pk, "description": entry.description,
            "author": entry.author.get_full_name() or entry.author.get_username(),
            "mine": entry.author_id == user_id,
            "created_at": entry.created_at.isoformat()}
    if entry.task_id:
        row["task_id"] = entry.task_id
    if entry.price_item_id:
        row["price_item_id"] = entry.price_item_id
    return row


@never_cache
@require_http_methods(["GET", "POST"])
def order_work_log(request, slug, pk):
    _repair_context(request)
    if not work_log_schema_ready():
        return JsonResponse({"error": "Журнал работ пока недоступен: требуется миграция."}, status=503)
    member = request.tenant.member
    if request.method == "GET":
        return JsonResponse({"items": [_work_log_json(entry, request.user.pk) for entry in work_log_rows(
            organization=request.organization, user=request.user, member=member, order_id=pk,
        )]})
    if any(key in request.POST for key in ("organization", "organization_id", "order", "order_id", "author", "author_id", "price", "unit_price")):
        raise PermissionDenied
    try:
        entry, changed = add_repair_work_log(
            organization=request.organization, user=request.user, member=member, order_id=pk,
            description=request.POST.get("description"), operation_key=request.POST.get("operation_key"),
            price_item_id=request.POST.get("price_item_id"),
        )
    except WorkLogConflict as exc:
        return JsonResponse({"error": exc.messages[0]}, status=409)
    except ValidationError as exc:
        return JsonResponse({"error": exc.messages[0]}, status=400)
    entry.author = request.user
    return JsonResponse({"item": _work_log_json(entry, request.user.pk), "changed": changed}, status=201 if changed else 200)


@never_cache
@require_POST
def order_work_add(request, slug, pk):
    _repair_context(request)
    member = request.tenant.member
    order_visible_to_member(request.organization, request.user, member, pk)
    require_work_writer(organization=request.organization, user=request.user, member=member)
    if any(key in request.POST for key in ("organization", "organization_id", "agreed_price")):
        raise PermissionDenied
    form = TenantWorkAddForm(request.POST, organization=request.organization)
    if not form.is_valid():
        return JsonResponse({"errors": {key: [str(error) for error in errors] for key, errors in form.errors.items()}}, status=400)
    try:
        work, changed = add_catalog_work(
            organization=request.organization, user=request.user, member=member, order_id=pk,
            template_id=form.cleaned_data["template_id"].pk if form.cleaned_data["template_id"] else None,
            name=form.cleaned_data["name"], quantity=form.cleaned_data["quantity"],
            unit_price=form.cleaned_data["unit_price"], comment=form.cleaned_data["comment"],
            token=form.cleaned_data["token"],
        )
    except WorkCreationConflict as exc:
        return JsonResponse({"error": exc.messages[0]}, status=409)
    except ValidationError as exc:
        return JsonResponse({"error": exc.messages[0]}, status=400)
    return JsonResponse({"id": work.pk, "changed": changed}, status=201 if changed else 200)


@never_cache
@require_POST
def order_work_update(request, slug, pk, work_pk):
    _repair_context(request)
    member = request.tenant.member
    order_visible_to_member(request.organization, request.user, member, pk)
    require_work_writer(organization=request.organization, user=request.user, member=member)
    if any(key in request.POST for key in ("organization", "organization_id", "agreed_price", "final_price", "finance_repair", "paid_amount")):
        raise PermissionDenied
    form = TenantWorkUpdateForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"errors": {key: [str(error) for error in errors] for key, errors in form.errors.items()}}, status=400)
    try:
        _, changed = update_catalog_work(
            organization=request.organization, user=request.user, member=member,
            order_id=pk, work_id=work_pk, token=form.cleaned_data["token"],
            name=form.cleaned_data["name"], quantity=form.cleaned_data["quantity"],
            unit_price=form.cleaned_data["unit_price"], comment=form.cleaned_data["comment"],
        )
    except WorkCreationConflict as exc:
        return JsonResponse({"error": exc.messages[0]}, status=409)
    except ValidationError as exc:
        return JsonResponse({"error": exc.messages[0]}, status=400)
    return JsonResponse({"id": work_pk, "changed": changed})


@never_cache
@require_POST
def order_work_delete(request, slug, pk, work_pk):
    _repair_context(request)
    member = request.tenant.member
    order_visible_to_member(request.organization, request.user, member, pk)
    require_work_writer(organization=request.organization, user=request.user, member=member)
    if any(key in request.POST for key in ("organization", "organization_id", "agreed_price", "final_price", "finance_repair", "paid_amount")):
        raise PermissionDenied
    try:
        changed = delete_catalog_work(
            organization=request.organization, user=request.user, member=member,
            order_id=pk, work_id=work_pk, token=request.POST.get("token", ""),
        )
    except ValidationError as exc:
        return JsonResponse({"error": exc.messages[0]}, status=400)
    return JsonResponse({"id": work_pk, "changed": changed})


@never_cache
@require_POST
def order_status(request, slug, pk):
    _repair_context(request)
    order_visible_to_member(request.organization, request.user, request.tenant.member, pk)
    target = request.POST.get("status", "")
    if target not in STATUS_TARGETS:
        return JsonResponse({"error": "Этот переход недоступен. Выдача выполняется отдельным действием."}, status=400)
    try:
        _, changed = change_tenant_status(
            organization=request.organization, user=request.user,
            member=request.tenant.member, pk=pk, new_status=target,
            workflow_status_id=request.POST.get("workflow_status_id") or None,
            workflow_revision=request.POST.get("workflow_revision") or None,
            operation_key=request.POST.get("operation_key") or None,
            completion_result=request.POST.get("completion_result", ""),
            completion_reason=request.POST.get("completion_reason", ""),
            completion_confirmed=request.POST.get("completion_confirmed") == "1",
            cancel_reason=request.POST.get("cancel_reason", ""),
            require_saved=True,
        )
    except ValidationError as exc:
        return JsonResponse({"error": exc.messages[0]}, status=400)
    return JsonResponse({"changed": changed})


@never_cache
@require_POST
def order_assign(request, slug, pk):
    _repair_context(request)
    order_visible_to_member(request.organization, request.user, request.tenant.member, pk)
    try:
        _, changed = assign_master(
            organization=request.organization, actor=request.user,
            order_id=pk, member_id=request.POST.get("member_id", ""),
        )
    except ValidationError as exc:
        return JsonResponse({"error": exc.messages[0]}, status=400)
    return JsonResponse({"changed": changed})


@never_cache
@require_GET
def shell(request, slug, pk=None, client_pk=None, supplier_pk=None):
    _repair_context(request)
    if request.resolver_match.url_name in {"repair_react_shell", "repair_react_entry"}:
        return redirect("tenant_crm:repair_react_orders", slug=slug)
    if request.resolver_match.url_name in {"repair_react_appointments", "repair_react_capacity"}:
        from .repair_planning_api import access
        access(request)
    is_new = request.resolver_match.url_name == "repair_react_order_new"
    if is_new:
        from .intake_services import require_intake_create
        require_intake_create(request.organization, request.user, request.tenant.member)
    if pk is not None:
        order_visible_to_member(request.organization, request.user, request.tenant.member, pk)
    if client_pk is not None or request.resolver_match.url_name == "repair_react_clients":
        _require_client_reader(request)
    if request.resolver_match.url_name == "repair_react_services":
        require_catalog_manager(organization=request.organization, user=request.user, member=request.tenant.member)
    if request.resolver_match.url_name == "repair_react_stock":
        require_stock_view(request)
    if request.resolver_match.url_name == "repair_react_payroll":
        try:
            require_finance(request.organization, request.user, request.tenant.member,
                            FinancialPermissionGrant.Code.VIEW_ALL_PAYROLL)
        except PermissionDenied:
            require_finance(request.organization, request.user, request.tenant.member,
                            FinancialPermissionGrant.Code.MANAGE_PAYROLL)
    if request.resolver_match.url_name == "repair_react_my_salary":
        from .repair_my_salary_api import _employee
        _employee(request)
    if request.resolver_match.url_name == "repair_react_employees":
        from .repair_employees_api import _access
        _access(request)
    if request.resolver_match.url_name == "repair_react_settings":
        from .repair_settings_api import _access
        _access(request)
    if request.resolver_match.url_name == "repair_react_distributions":
        try:
            require_finance(request.organization, request.user, request.tenant.member,
                            FinancialPermissionGrant.Code.VIEW_FINANCE)
        except PermissionDenied:
            require_finance(request.organization, request.user, request.tenant.member,
                            FinancialPermissionGrant.Code.MANAGE_INCOME_EXPENSE)
    if request.resolver_match.url_name == "repair_react_analytics":
        require_finance(request.organization, request.user, request.tenant.member,
                        FinancialPermissionGrant.Code.VIEW_FINANCE)
    if request.resolver_match.url_name == "repair_react_finance":
        try:
            require_finance(request.organization, request.user, request.tenant.member,
                            FinancialPermissionGrant.Code.VIEW_FINANCE)
        except PermissionDenied:
            require_finance(request.organization, request.user, request.tenant.member,
                            FinancialPermissionGrant.Code.MANAGE_INCOME_EXPENSE)
    if request.resolver_match.url_name in {"repair_react_suppliers", "repair_react_supplier_detail"}:
        require_purchasing(request)
    if supplier_pk is not None and not Supplier.objects.filter(
        pk=supplier_pk, organization=request.organization,
    ).exists():
        raise Http404
    if client_pk is not None:
        client_for_organization(request.organization, client_pk)
    js_path = finders.find("repair/react/app.js")
    css_path = finders.find("repair/react/app.css")
    if not js_path or not css_path:
        return HttpResponse("React CRM ремонта не собрана. Выполните npm run build:django в frontend/repair.", status=503)
    asset_version = f"{Path(js_path).stat().st_mtime_ns:x}-{Path(css_path).stat().st_mtime_ns:x}"
    new_repair = False
    if pk is not None:
        from .models import ExperimentalRepairWorkspace
        from .work_policy_services import new_repair_schema_available
        if new_repair_schema_available():
            new_repair = ExperimentalRepairWorkspace.objects.filter(organization=request.organization, order_id=pk).exists()
    return render(request, "tenancy/repair_react.html", {
        "new_repair": new_repair,
        "new_works_url": reverse("tenant_crm:experimental_repair_works", kwargs={"slug": slug, "pk": pk}) if new_repair else "",
        "new_available_url": reverse("tenant_crm:repair_react_order_parts_available_api", kwargs={"slug": slug, "pk": pk}) if new_repair else "",
        "new_finish_url": reverse("tenant_crm:experimental_repair_finish", kwargs={"slug": slug, "pk": pk}) if new_repair else "",
        "new_advance_url": reverse("tenant_crm:experimental_repair_advance", kwargs={"slug": slug, "pk": pk}) if new_repair else "",
        "asset_version": asset_version,
        "api_url": reverse("tenant_crm:repair_react_context", kwargs={"slug": slug}),
        "dashboard_url": reverse("tenant_crm:repair_react_dashboard", kwargs={"slug": slug}),
        "orders_api_url": reverse("tenant_crm:repair_react_orders_api", kwargs={"slug": slug}),
        "clients_api_url": reverse("tenant_crm:repair_react_clients_api", kwargs={"slug": slug}),
        "client_create_token_url": reverse("tenant_crm:repair_react_client_create_token", kwargs={"slug": slug}),
        "services_api_url": reverse("tenant_crm:repair_react_services_api", kwargs={"slug": slug}),
        "service_create_token_url": reverse("tenant_crm:repair_react_service_create_token", kwargs={"slug": slug}),
        "stock_api_url": reverse("tenant_crm:repair_react_stock_api", kwargs={"slug": slug}),
        "analytics_api_url": reverse("tenant_crm:repair_react_analytics_api", kwargs={"slug": slug}),
        "finance_api_url": reverse("tenant_crm:repair_react_finance_api", kwargs={"slug": slug}),
        "payroll_api_url": reverse("tenant_crm:repair_react_payroll_periods_api", kwargs={"slug": slug}),
        "my_salary_api_url": reverse("tenant_crm:repair_react_my_salary_api", kwargs={"slug": slug}),
        "employees_api_url": reverse("tenant_crm:repair_react_employees_api", kwargs={"slug": slug}),
        "settings_api_url": reverse("tenant_crm:repair_react_settings_api", kwargs={"slug": slug}),
        "employee_create_options_url": reverse("tenant_crm:repair_react_employee_create_options", kwargs={"slug": slug}),
        "employee_create_url": reverse("tenant_crm:repair_react_employee_create", kwargs={"slug": slug}),
        "employee_invite_url": reverse("tenant_crm:repair_react_employee_invite", kwargs={"slug": slug}),
        "can_create_employee": request.tenant.role == OrganizationMember.Role.OWNER,
        "stock_suppliers_api_url": reverse("tenant_crm:repair_react_stock_suppliers_api", kwargs={"slug": slug}),
        "stock_history_api_url": reverse("tenant_crm:repair_react_stock_history_api", kwargs={"slug": slug}),
        "supplier_detail_api_url": reverse("tenant_crm:repair_react_supplier_detail_api", kwargs={"slug": slug, "supplier_pk": supplier_pk}) if supplier_pk is not None else "",
        "supplier_history_api_url": reverse("tenant_crm:repair_react_supplier_history_api", kwargs={"slug": slug, "supplier_pk": supplier_pk}) if supplier_pk is not None else "",
        "supplier_payment_options_url": reverse("tenant_crm:repair_react_supplier_payment_options", kwargs={"slug": slug, "supplier_pk": supplier_pk}) if supplier_pk is not None else "",
        "supplier_payment_create_url": reverse("tenant_crm:repair_react_supplier_payment_create", kwargs={"slug": slug, "supplier_pk": supplier_pk}) if supplier_pk is not None else "",
        "supplier_payment_enabled": payment_operation_available() if supplier_pk is not None else False,
        "supplier_create_token_url": reverse("tenant_crm:repair_react_supplier_create_token", kwargs={"slug": slug}),
        "supplier_create_api_url": reverse("tenant_crm:repair_react_supplier_create_api", kwargs={"slug": slug}),
        "supplier_creation_enabled": supplier_creation_available() if request.resolver_match.url_name == "repair_react_suppliers" else False,
        "supplier_update_api_url": reverse("tenant_crm:repair_react_supplier_update_api", kwargs={"slug": slug, "supplier_pk": supplier_pk}) if supplier_pk is not None else "",
        "stock_receipt_options_url": reverse("tenant_crm:repair_react_stock_receipt_options", kwargs={"slug": slug}),
        "stock_receipt_create_url": reverse("tenant_crm:repair_react_stock_receipt_create", kwargs={"slug": slug}),
        "stock_return_available_url": reverse("tenant_crm:repair_supplier_return_available", kwargs={"slug": slug}),
        "stock_return_enabled": (request.resolver_match.url_name == "repair_react_stock"
                                 and can_receive_stock(request) and supplier_return_schema_ready()),
        "stock_receipt_enabled": (request.resolver_match.url_name == "repair_react_stock"
                                  and can_receive_stock(request)
                                  and getattr(settings, "REPAIR_REACT_RECEIPTS_ENABLED", True)
                                  and receipt_hash_column_available()),
        "client_detail_api_url": reverse("tenant_crm:repair_react_client_detail_api", kwargs={"slug": slug, "client_pk": client_pk}) if client_pk is not None else "",
        "order_detail_api_url": reverse("tenant_crm:repair_react_order_detail_api", kwargs={"slug": slug, "pk": pk}) if pk is not None else "",
        "react_overview_url": reverse("tenant_crm:repair_react_shell", kwargs={"slug": slug}),
        "react_orders_url": reverse("tenant_crm:repair_react_orders", kwargs={"slug": slug}),
        "react_clients_url": reverse("tenant_crm:repair_react_clients", kwargs={"slug": slug}),
        "react_services_url": reverse("tenant_crm:repair_react_services", kwargs={"slug": slug}),
        "react_stock_url": reverse("tenant_crm:repair_react_stock", kwargs={"slug": slug}),
        "react_analytics_url": reverse("tenant_crm:repair_react_analytics", kwargs={"slug": slug}),
        "react_finance_url": reverse("tenant_crm:repair_react_finance", kwargs={"slug": slug}),
        "react_payroll_url": reverse("tenant_crm:repair_react_payroll", kwargs={"slug": slug}),
        "react_distributions_url": reverse("tenant_crm:repair_react_distributions", kwargs={"slug": slug}),
        "my_salary_url": reverse("tenant_crm:repair_react_my_salary", kwargs={"slug": slug}),
        "react_employees_url": reverse("tenant_crm:repair_react_employees", kwargs={"slug": slug}),
        "react_settings_url": reverse("tenant_crm:repair_react_settings", kwargs={"slug": slug}),
        "react_suppliers_url": reverse("tenant_crm:repair_react_suppliers", kwargs={"slug": slug}),
        "orders_url": reverse("tenant_crm:repair_react_orders", kwargs={"slug": slug}),
        "order_create_url": "",
        "react_order_create_url": reverse("tenant_crm:repair_react_order_new", kwargs={"slug": slug}),
        "intake_api_url": reverse("tenant_crm:repair_intake_options", kwargs={"slug": slug}),
        "legacy_url": reverse("workbench"),
        "csrf_token": get_token(request),
        "page": "appointments" if request.resolver_match.url_name == "repair_react_appointments" else "capacity" if request.resolver_match.url_name == "repair_react_capacity" else "order_detail" if pk is not None else "client_detail" if client_pk is not None else "supplier_detail" if supplier_pk is not None else "suppliers" if request.resolver_match.url_name == "repair_react_suppliers" else "clients" if request.resolver_match.url_name == "repair_react_clients" else "services" if request.resolver_match.url_name == "repair_react_services" else "stock" if request.resolver_match.url_name == "repair_react_stock" else "analytics" if request.resolver_match.url_name == "repair_react_analytics" else "finance" if request.resolver_match.url_name == "repair_react_finance" else "employees" if request.resolver_match.url_name == "repair_react_employees" else "settings" if request.resolver_match.url_name == "repair_react_settings" else "my_salary" if request.resolver_match.url_name == "repair_react_my_salary" else "distributed" if request.resolver_match.url_name == "repair_react_distributions" else "payroll" if request.resolver_match.url_name == "repair_react_payroll" else "order_new" if is_new else "orders",
    })
