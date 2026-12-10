"""Read-only tenant staff views; no staff or permission changes."""

from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, Paginator
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import FinancialPermissionGrant, Organization, OrganizationMember
from .services import has_financial_permission
from .staff_services import staff_permission_rows


def can_view_employees(request):
    member = request.tenant.member
    if (not request.user.is_authenticated or not request.user.is_active
            or request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR
            or not request.organization.is_active or member is None
            or member.organization_id != request.organization.pk
            or member.user_id != request.user.pk
            or member.status != OrganizationMember.Status.APPROVED):
        return False
    return (member.role == OrganizationMember.Role.OWNER
            or member.role == OrganizationMember.Role.ADMIN and has_financial_permission(
                member=member, code=FinancialPermissionGrant.Code.MANAGE_WORKSHOP_SETTINGS))


def _access(request):
    if not can_view_employees(request):
        raise PermissionDenied


def _can_view_percent(request):
    member = request.tenant.member
    return (member.role == OrganizationMember.Role.OWNER
            or has_financial_permission(member=member, code=FinancialPermissionGrant.Code.VIEW_ALL_PAYROLL)
            or has_financial_permission(member=member, code=FinancialPermissionGrant.Code.MANAGE_PAYROLL))


def _members(request):
    # Match the existing Django staff list. Invitations and owner accounts are separate flows.
    return OrganizationMember.objects.filter(
        organization=request.organization,
        status__in=(OrganizationMember.Status.APPROVED, OrganizationMember.Status.SUSPENDED),
    ).exclude(role=OrganizationMember.Role.OWNER).select_related("user", "employee").order_by("role", "user__username", "pk")


def _name(member, email):
    if member.employee_id:
        return member.employee.name
    return member.user.get_full_name() or email or "Сотрудник"


def effective_access(member):
    return (
        member.status == OrganizationMember.Status.APPROVED
        and member.user.is_active and not member.must_change_password
        and (
            member.role != OrganizationMember.Role.MASTER
            or member.employee_id is not None and member.employee.is_active
        )
    )


def _row(request, member):
    identity = getattr(member.user, "account_identity", None)
    email = member.user.email
    row = {"id": member.pk, "name": _name(member, email), "email": email,
           "role": member.role, "role_label": member.get_role_display(),
           "status": member.status, "status_label": member.get_status_display(),
           "active": effective_access(member),
           "can_reactivate": member.status == OrganizationMember.Status.SUSPENDED and member.had_approved_access,
           "joined_at": member.created_at.isoformat()}
    if member.role == OrganizationMember.Role.ADMIN:
        row["active_permissions"] = [permission["label"] for permission in _permissions(member)
                                     if permission["active"]]
    if _can_view_percent(request) and member.role == OrganizationMember.Role.MASTER and member.employee_id:
        row["percent"] = str(member.employee.default_percent)
    return row


def _member(request, member_id):
    member = _members(request).filter(pk=member_id).first()
    if member is None:
        raise Http404
    return member


def _permissions(member):
    if member.role != OrganizationMember.Role.ADMIN:
        return []
    return staff_permission_rows(member)


@never_cache
@require_GET
def listing(request, slug):
    _access(request)
    role = request.GET.get("role", "all")
    activity = request.GET.get("activity", "all")
    query = request.GET.get("q", "").strip()
    if role not in ("all", OrganizationMember.Role.ADMIN, OrganizationMember.Role.MASTER):
        return JsonResponse({"error": "Неизвестная роль."}, status=400)
    if activity not in ("all", "active", "inactive") or len(query) > 120:
        return JsonResponse({"error": "Некорректный фильтр."}, status=400)
    rows = _members(request)
    if role != "all":
        rows = rows.filter(role=role)
    if query:
        rows = rows.filter(Q(employee__name__icontains=query)
                           | Q(user__email__icontains=query)
                           | Q(user__first_name__icontains=query) | Q(user__last_name__icontains=query))
    active = Q(status=OrganizationMember.Status.APPROVED, user__is_active=True, must_change_password=False) & (
        Q(role=OrganizationMember.Role.ADMIN) | Q(employee__is_active=True)
    )
    if activity == "active":
        rows = rows.filter(active)
    elif activity == "inactive":
        rows = rows.exclude(active)
    raw_page = request.GET.get("page", "1")
    if not raw_page.isascii() or not raw_page.isdecimal() or len(raw_page) > 9 or int(raw_page) < 1:
        return JsonResponse({"error": "Некорректная страница."}, status=400)
    paginator = Paginator(rows, 10)
    try:
        page = paginator.page(int(raw_page))
    except EmptyPage:
        return JsonResponse({"error": "Страница не найдена."}, status=400)
    return JsonResponse({"items": [_row(request, member) for member in page.object_list],
                         "pagination": {"page": page.number, "total": paginator.count,
                                        "total_pages": paginator.num_pages,
                                        "has_next": page.has_next(), "has_previous": page.has_previous()},
                         "filters": {"q": query, "role": role, "activity": activity}})


@never_cache
@require_GET
def detail(request, slug, member_id):
    _access(request)
    member = _member(request, member_id)
    row = _row(request, member)
    row["permissions"] = _permissions(member)
    if _can_view_percent(request) and member.role == OrganizationMember.Role.MASTER and member.employee_id:
        row["pay_interval_days"] = member.employee.pay_interval_days
        row["pay_schedule_start"] = (member.employee.pay_schedule_start.isoformat()
                                     if member.employee.pay_schedule_start else None)
    return JsonResponse({"employee": row})


@never_cache
@require_GET
def permissions(request, slug, member_id):
    _access(request)
    member = _member(request, member_id)
    return JsonResponse({"member_id": member.pk, "role": member.role,
                         "permissions": _permissions(member)})
