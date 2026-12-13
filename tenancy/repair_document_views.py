"""Original repair order editing and print views inside the platform tenant router."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from crm.document_context import document_contact_context
from crm.models import CRMEvent, CRMOrder

from .branding_views import workshop_logo_url
from .checkout_services import may_auto_print_warranty
from .document_services import document_for_organization, effective_document_contacts, warranty_performed_works
from .intake_forms import TenantOrderEditForm
from .lifecycle_services import _locked_order, require_lifecycle_writer
from .order_services import order_writable_by_member
from .intake_forms import IssuedOwnerEditForm
from .models import OrganizationMember
from uuid import uuid4
from django.http import JsonResponse
from .order_form_json import wants_json, form_json


ORDER_EDIT_EVENTS = {
    "issue_description": (CRMEvent.Type.DIAGNOSTIC, "Описание неисправности изменено."),
    "diagnostic_result": (CRMEvent.Type.DIAGNOSTIC, "Результат диагностики изменён."),
    "internal_note": (CRMEvent.Type.DIAGNOSTIC, "Внутренняя заметка изменена."),
    "warranty_days": (CRMEvent.Type.WARRANTY, "Гарантия изменена."),
    "estimated_work_minutes_snapshot": (CRMEvent.Type.DIAGNOSTIC, "Плановое время изменено."),
}
ORDER_EDIT_CLOSED = {CRMOrder.Status.CANCELED}


@transaction.atomic
def _save_order_edit(organization, user, member, pk, cleaned_data):
    # Never accept financial/assignment fields through this operational endpoint.
    if set(cleaned_data) - set(ORDER_EDIT_EVENTS):
        raise PermissionDenied
    writer = require_lifecycle_writer(organization=organization, user=user, member=member, lock=True)
    order = _locked_order(organization, pk, writer)
    if order.status in ORDER_EDIT_CLOSED:
        raise PermissionDenied
    before = {field: getattr(order, field) for field in cleaned_data}
    changed = {field: value for field, value in cleaned_data.items() if value != before[field]}
    if not changed:
        return
    for field, value in changed.items():
        setattr(order, field, value)
    order.full_clean()
    order.save(update_fields=[*changed, "updated_at"])
    for field, value in changed.items():
        event_type, description = ORDER_EDIT_EVENTS[field]
        CRMEvent.objects.create(
            order=order, author=user, event_type=event_type, description=description,
            old_value=str(before[field] if before[field] is not None else "")[:255],
            new_value=str(value if value is not None else "")[:255],
        )


@require_http_methods(["GET", "POST"])
def order_edit(request, slug, pk):
    organization, user, member = request.organization, request.user, request.tenant.member
    current = order_writable_by_member(organization, user, member, pk)
    if current["status"] in ORDER_EDIT_CLOSED:
        raise PermissionDenied
    order = get_object_or_404(CRMOrder, pk=pk, organization=organization)
    if request.method == "POST" and any(field in request.POST for field in (
        "final_price", "agreed_price", "paid_amount", "employee", "employee_id",
        "master_percent", "finance_repair", "finance_repair_id", "issued_at", "status",
    )):
        raise PermissionDenied
    owner_issued = order.status == CRMOrder.Status.ISSUED and member.role == OrganizationMember.Role.OWNER
    if not owner_issued and any(key in request.POST for key in ("correction_price", "expected_price", "correction_reason")):
        raise PermissionDenied
    form_class = IssuedOwnerEditForm if owner_issued else TenantOrderEditForm
    form = form_class(request.POST if request.method == "POST" else None, instance=order,
        initial={"correction_price": order.final_price, "expected_price": order.final_price, "operation_key": uuid4()})
    if order.is_quick:
        for field in ("warranty_days", "estimated_work_minutes_snapshot", "diagnostic_result"):
            form.fields.pop(field, None)
        form.fields["issue_description"].label = "Выполненная работа"
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                if owner_issued:
                    from .issued_price_services import correct_issued_price
                    data = form.cleaned_data
                    if data["correction_price"] != data["expected_price"]:
                        correct_issued_price(organization=organization, user=user, member=member, pk=pk,
                            new_price=data["correction_price"], expected_price=data["expected_price"],
                            reason=data["correction_reason"], operation_key=data["operation_key"])
                _save_order_edit(organization, user, member, pk,
                    {key: value for key, value in form.cleaned_data.items() if key in ORDER_EDIT_EVENTS})
        except ValidationError as error:
            form.add_error(None, ValidationError(error.messages))
        else:
            if wants_json(request):
                return JsonResponse({"ok": True, "message": "Заказ обновлён."})
            messages.success(request, "Ремонт обновлён.")
            return redirect("tenant_crm:repair_react_order_detail", slug=slug, pk=pk)
    if wants_json(request):
        return form_json(form, number=order.number, status=order.get_status_display())
    return render(request, "crm/tenant_order_edit.html", {
        "form": form, "order": order,
        "organization_logo_url": workshop_logo_url(organization),
    })


@require_GET
def _document(request, pk, title, template, *, auto_print=False, allow_issued_warranty=False):
    organization_logo_url = workshop_logo_url(request.organization)
    order, configuration = document_for_organization(
        organization=request.organization, user=request.user,
        member=request.tenant.member, pk=pk,
        allow_issued_warranty=allow_issued_warranty,
    )
    if configuration is None and request.organization.slug == "tehsfera":
        from crm.models import CRMDocumentSettings
        configuration = CRMDocumentSettings.load()
    if configuration is None:
        effective_contacts = {}
    else:
        effective_contacts = effective_document_contacts(configuration, request.organization)
    if configuration is None:
        return render(request, "crm/tenant_document_missing.html", {
            "order": order, "organization_logo_url": organization_logo_url,
        }, status=409)
    configuration.address = effective_contacts["address"]
    configuration.phone = effective_contacts["phone"]
    completion_event = None
    completion_result = ""
    if allow_issued_warranty:
        completion_event = CRMEvent.objects.filter(
            order=order, event_type=CRMEvent.Type.STATUS,
            workflow_to_system=CRMOrder.Status.READY,
            description__startswith="Ремонт завершён. Результат: ",
        ).order_by("-created_at", "-pk").first()
        if completion_event:
            completion_result = completion_event.description[len("Ремонт завершён. Результат: "):].split(
                ". Причина незавершённых задач:", 1,
            )[0]
    from .work_services import is_new_repair_order
    experimental_works = order.work_items.all() if is_new_repair_order(order) else None
    return render(request, template, {
        "order": order, "settings": configuration, "document_title": title, "experimental_works": experimental_works,
        "organization_logo_url": organization_logo_url,
        "auto_print": auto_print,
        "completion_result": completion_result,
        "warranty_works": warranty_performed_works(
            organization=request.organization, order=order,
        ) if allow_issued_warranty else None,
        **document_contact_context(configuration, request),
    })


@require_GET
def receipt(request, slug, pk):
    return _document(request, pk, "Квитанция", "crm/documents/tenant_receipt.html")


@require_GET
def act(request, slug, pk):
    return _document(request, pk, "Акт", "crm/documents/tenant_act.html")


@require_GET
def warranty(request, slug, pk):
    auto_print = request.GET.get("print") == "1" and may_auto_print_warranty(
        organization=request.organization, order_id=pk,
        token=request.GET.get("token"),
    )
    return _document(
        request, pk, "Гарантийный талон", "crm/documents/tenant_warranty.html",
        auto_print=auto_print, allow_issued_warranty=True,
    )
