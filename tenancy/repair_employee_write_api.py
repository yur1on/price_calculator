"""React staff administration using the platform account and invitations."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from crm_portal.forms import InviteForm
from crm_portal.invitations import INVITATION_MESSAGE, INVITATION_RATE_LIMIT, send_staff_invitation

from .models import FinancialPermissionGrant, Organization, OrganizationMember
from .repair_employees_api import effective_access
from .staff_services import (
    change_member_role,
    set_master_percent,
    set_staff_access,
    set_staff_permissions,
    staff_permission_rows,
)


def _owner(request):
    member = request.tenant.member
    if (not request.user.is_authenticated or not request.user.is_active
            or request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR
            or not request.organization.is_active or member is None
            or member.organization_id != request.organization.pk or member.user_id != request.user.pk
            or member.role != OrganizationMember.Role.OWNER
            or member.status != OrganizationMember.Status.APPROVED):
        raise PermissionDenied


def _errors(form):
    return {name: [str(message) for message in messages] for name, messages in form.errors.items()}


def _validation_errors(exc):
    if hasattr(exc, "message_dict"):
        return {name: [str(message) for message in messages] for name, messages in exc.message_dict.items()}
    return {"__all__": [str(message) for message in exc.messages]}


def _valid_fields(data, allowed):
    return set(data).issubset(allowed) and all(len(data.getlist(name)) == 1 for name in data)


@never_cache
@require_GET
def options(request, slug):
    _owner(request)
    return JsonResponse({
        "can_invite": True,
        "can_create": False,
        "roles": [{"value": value, "label": label} for value, label in InviteForm.base_fields["role"].choices],
    })


@never_cache
@require_POST
def create(request, slug):
    _owner(request)
    return JsonResponse({"error": "Пригласите сотрудника по email его подтверждённого аккаунта."}, status=405)


@never_cache
@require_POST
def invite(request, slug):
    _owner(request)
    if request.FILES or not _valid_fields(request.POST, {"email", "role"}):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    form = InviteForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"errors": _errors(form)}, status=400)
    if not send_staff_invitation(request, **form.cleaned_data):
        return JsonResponse({"error": INVITATION_RATE_LIMIT}, status=429)
    return JsonResponse({"message": INVITATION_MESSAGE})


@never_cache
@require_POST
def role(request, slug, member_id):
    _owner(request)
    if request.FILES or not _valid_fields(request.POST, {"role"}) or "role" not in request.POST:
        return JsonResponse({"error": "Укажите одну допустимую роль."}, status=400)
    try:
        member = change_member_role(
            organization=request.organization, actor=request.user,
            member_id=member_id, role=request.POST["role"],
        )
    except ValidationError as exc:
        return JsonResponse({"errors": _validation_errors(exc)}, status=400)
    return JsonResponse({"member_id": member.pk, "role": member.role})


@never_cache
@require_POST
def permissions(request, slug, member_id):
    _owner(request)
    if request.FILES or set(request.POST) - {"permissions"}:
        return JsonResponse({"error": "Форма содержит неизвестные поля."}, status=400)
    enabled = request.POST.getlist("permissions")
    if len(enabled) != len(set(enabled)) or set(enabled) - set(FinancialPermissionGrant.Code.values):
        return JsonResponse({"error": "Указано неизвестное или повторяющееся разрешение."}, status=400)
    try:
        member = set_staff_permissions(
            organization=request.organization, actor=request.user,
            member_id=member_id, enabled_codes=enabled,
        )
    except ValidationError as exc:
        return JsonResponse({"errors": _validation_errors(exc)}, status=400)
    return JsonResponse({"member_id": member.pk, "permissions": staff_permission_rows(member)})


@never_cache
@require_POST
def percent(request, slug, member_id):
    _owner(request)
    if request.FILES or not _valid_fields(request.POST, {"percent"}) or "percent" not in request.POST:
        return JsonResponse({"error": "Укажите один процент начисления."}, status=400)
    try:
        employee = set_master_percent(
            organization=request.organization, actor=request.user,
            member_id=member_id, percent=request.POST["percent"],
        )
    except ValidationError as exc:
        return JsonResponse({"errors": _validation_errors(exc)}, status=400)
    return JsonResponse({"member_id": member_id, "percent": str(employee.default_percent)})


@never_cache
@require_POST
def access(request, slug, member_id):
    _owner(request)
    if request.FILES or not _valid_fields(request.POST, {"active"}) or request.POST.get("active") not in {"0", "1"}:
        return JsonResponse({"error": "Укажите допустимое состояние доступа."}, status=400)
    member = set_staff_access(
        organization=request.organization, actor=request.user,
        member_id=member_id, active=request.POST["active"] == "1",
    )
    return JsonResponse({
        "member_id": member.pk, "status": member.status, "active": effective_access(member),
    })
