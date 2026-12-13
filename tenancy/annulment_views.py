from uuid import uuid4
from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import render, redirect
from django.views.decorators.http import require_http_methods
from .annulment_services import annul_order
from .lifecycle_services import require_lifecycle_writer
from .models import OrganizationMember
from .order_form_json import wants_json, form_json
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from crm.models import CRMOrder


class AnnulmentForm(forms.Form):
    reason = forms.CharField(label="Причина удаления", max_length=2000, widget=forms.Textarea)
    parts = forms.ChoiceField(label="Использованные детали", choices=(("keep", "Не возвращены на склад"), ("return", "Возвращены на склад")))
    confirmed = forms.BooleanField(label="Подтверждаю аннулирование с сохранением истории")
    operation_key = forms.UUIDField(widget=forms.HiddenInput)


@require_http_methods(["GET", "POST"])
def annul(request, slug, pk):
    member = require_lifecycle_writer(organization=request.organization, user=request.user, member=request.tenant.member)
    if member.role != OrganizationMember.Role.OWNER:
        raise PermissionDenied
    order = get_object_or_404(CRMOrder, pk=pk, organization=request.organization)
    form = AnnulmentForm(request.POST if request.method == "POST" else None, initial={"operation_key": uuid4(), "parts": "keep"})
    if request.method == "POST" and form.is_valid():
        try:
            annul_order(organization=request.organization, user=request.user, member=member, pk=pk,
                reason=form.cleaned_data["reason"], return_parts=form.cleaned_data["parts"] == "return",
                confirmed=form.cleaned_data["confirmed"], operation_key=form.cleaned_data["operation_key"])
        except ValidationError as error:
            form.add_error(None, error)
        else:
            if wants_json(request):
                return JsonResponse({"ok": True, "message": "Заказ аннулирован."})
            return redirect("tenant_crm:repair_react_orders", slug=slug)
    if wants_json(request):
        return form_json(form, number=order.number, status=order.get_status_display(),
            has_parts=order.part_usages.filter(status="installed").exists())
    return render(request, "crm/tenant_annulment.html", {"form": form})
