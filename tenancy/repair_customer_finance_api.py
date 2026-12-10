"""React adapters for the existing tenant price and customer-payment services."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .order_services import order_visible_to_member
from .payment_services import (
    ACCEPT_CODE, PaymentConflict, accept_customer_payment, require_payment_permission,
)
from .price_services import (
    PriceConflict, change_agreed_price, confirm_final_price, require_price_manager,
)
from .repair_react_views import _repair_context
from .repair_completion_services import complete_priced_order


def _access(request, pk, *, payment=False):
    _repair_context(request)
    member = request.tenant.member
    if payment:
        require_payment_permission(
            organization=request.organization, user=request.user, member=member, code=ACCEPT_CODE,
        )
    else:
        require_price_manager(
            organization=request.organization, user=request.user, member=member,
        )
    order_visible_to_member(request.organization, request.user, member, pk)
    if any(field in request.POST for field in ("organization", "organization_id", "order", "order_id", "paid_amount", "finance_repair")):
        raise PermissionDenied


def _result(exc):
    return JsonResponse({"error": exc.messages[0]}, status=409 if isinstance(exc, (PriceConflict, PaymentConflict)) else 400)


@never_cache
@require_POST
def agreed_price(request, slug, pk):
    _access(request, pk)
    try:
        _, changed = change_agreed_price(
            organization=request.organization, user=request.user, member=request.tenant.member,
            order_id=pk, expected_price=request.POST.get("expected_price"),
            new_price=request.POST.get("new_price"), reason=request.POST.get("reason"),
            operation_key=request.POST.get("operation_key"),
        )
    except ValidationError as exc:
        return _result(exc)
    return JsonResponse({"changed": changed})


@never_cache
@require_POST
def final_price(request, slug, pk):
    _access(request, pk)
    try:
        _, changed = confirm_final_price(
            organization=request.organization, user=request.user, member=request.tenant.member,
            order_id=pk, expected_agreed=request.POST.get("expected_agreed"),
            final_price=request.POST.get("final_price"), operation_key=request.POST.get("operation_key"),
            free_confirmed=request.POST.get("free_confirmed") == "1",
            work_log_id=request.POST.get("work_log_id"),
        )
    except ValidationError as exc:
        return _result(exc)
    return JsonResponse({"changed": changed})


@never_cache
@require_POST
def complete(request, slug, pk):
    _access(request, pk)
    try:
        order, changed = complete_priced_order(
            organization=request.organization, user=request.user, member=request.tenant.member,
            order_id=pk, expected_agreed=request.POST.get("expected_agreed"),
            final_price=request.POST.get("final_price"),
            expected_works_total=request.POST.get("expected_works_total"),
            manual_parts_payload=request.POST.get("manual_parts"),
            price_operation_key=request.POST.get("price_operation_key"),
            status_operation_key=request.POST.get("status_operation_key"),
            workflow_revision=request.POST.get("workflow_revision"),
            workflow_status_id=request.POST.get("workflow_status_id") or None,
            completion_result=request.POST.get("completion_result", ""),
            completion_reason=request.POST.get("completion_reason", ""),
            free_confirmed=request.POST.get("free_confirmed") == "1",
            work_log_id=request.POST.get("work_log_id"),
        )
    except ValidationError as exc:
        return _result(exc)
    return JsonResponse({"changed": changed, "status": order.status,
                         "final_price": str(order.final_price),
                         "workflow_revision": order.workflow_revision})


@never_cache
@require_POST
def payment(request, slug, pk):
    _access(request, pk, payment=True)
    try:
        _, created = accept_customer_payment(
            organization=request.organization, user=request.user, member=request.tenant.member,
            order_id=pk, amount=request.POST.get("amount"),
            payment_method=request.POST.get("payment_method"), comment=request.POST.get("comment"),
            operation_key=request.POST.get("operation_key"),
        )
    except ValidationError as exc:
        return _result(exc)
    return JsonResponse({"created": created})
