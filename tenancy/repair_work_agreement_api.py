"""Tenant-only approved work scope API for version 2 repair orders."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .repair_work_agreement_services import (
    WorkAgreementConflict, agreement_preview, approve_work_scope,
)


@never_cache
@require_http_methods(["GET", "POST"])
def agreement(request, slug, pk):
    member = request.tenant.member
    if request.method == "GET":
        try:
            return JsonResponse(agreement_preview(
                organization=request.organization, user=request.user, member=member, order_id=pk,
            ))
        except ValidationError as exc:
            return JsonResponse({"error": exc.messages[0]}, status=400)
    allowed = {"expected_scope_hash", "amount", "note", "operation_key", "csrfmiddlewaretoken"}
    if request.FILES or set(request.POST) - allowed:
        raise PermissionDenied
    try:
        item, changed = approve_work_scope(
            organization=request.organization, user=request.user, member=member, order_id=pk,
            expected_scope_hash=request.POST.get("expected_scope_hash"),
            amount=request.POST.get("amount"), note=request.POST.get("note"),
            operation_key=request.POST.get("operation_key"),
        )
    except ValidationError as exc:
        return JsonResponse({"error": exc.messages[0]}, status=409 if isinstance(exc, WorkAgreementConflict) else 400)
    return JsonResponse({
        "changed": changed, "version": item.version, "state": item.state,
        "amount": str(item.amount), "scope_hash": item.scope_hash,
    }, status=201 if changed else 200)
