"""React adapter for the existing tenant issue service."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .issue_services import IssueConflict, issue_tenant_order, require_issue_permission
from .order_services import order_visible_to_member
from .repair_react_views import _repair_context


@never_cache
@require_POST
def issue(request, slug, pk):
    _repair_context(request)
    member = request.tenant.member
    require_issue_permission(
        organization=request.organization, user=request.user, member=member,
    )
    order_visible_to_member(request.organization, request.user, member, pk)
    if any(field in request.POST for field in (
        "organization", "organization_id", "order", "order_id", "paid_amount", "final_price", "finance_repair",
    )):
        raise PermissionDenied
    try:
        _, changed = issue_tenant_order(
            organization=request.organization, user=request.user, member=member,
            order_id=pk, free_reason=request.POST.get("free_reason"),
            operation_key=request.POST.get("operation_key"),
            confirmed=request.POST.get("confirm") == "1",
        )
    except ValidationError as exc:
        return JsonResponse({"error": exc.messages[0]}, status=409 if isinstance(exc, IssueConflict) else 400)
    return JsonResponse({"changed": changed})
