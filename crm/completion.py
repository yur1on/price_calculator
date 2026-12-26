"""Atomic ready transition using the original work, stock and cost services."""
import hashlib
import json
import logging
from uuid import uuid4, UUID
from django import forms
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.forms import inlineformset_factory, formset_factory
from django.http import Http404, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from accounts.access import is_tehsfera_admin
from finance.models import PartItem, PayrollPeriod, PayrollRepairSnapshot
from .forms import WorkItemForm, ExternalPartForm
from .models import CRMOrder, CRMWorkItem, CRMEvent, CRMOrderExternalPart, CRMOrderPartUsage
from .permissions import crm_permission_required
from .selectors import orders_for_user
from .services import change_status, install_part, return_part, save_external_part, add_event

SALT = "crm.repair-completion"

class CompletionExternalForm(ExternalPartForm):
    part_id = forms.ModelChoiceField(CRMOrderExternalPart.objects.none(), required=False, widget=forms.HiddenInput)
    def __init__(self, *args, order, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["part_id"].queryset = order.external_parts.filter(is_active=True)

class CompletionStockForm(forms.Form):
    part_item = forms.ModelChoiceField(PartItem.objects.filter(status=PartItem.Status.IN_STOCK), widget=forms.HiddenInput)
    display_name = forms.CharField(required=False, max_length=500, widget=forms.HiddenInput)

class CompletionForm(forms.Form):
    token = forms.CharField(widget=forms.HiddenInput)
    no_parts = forms.BooleanField(required=False, label="Ремонт выполнен без использования запчастей")
    remove_stock = forms.ModelMultipleChoiceField(CRMOrderPartUsage.objects.none(), required=False, widget=forms.CheckboxSelectMultiple)
    def __init__(self, *args, order, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["remove_stock"].queryset = order.part_usages.filter(status="installed")

WorkSet = inlineformset_factory(CRMOrder, CRMWorkItem, form=WorkItemForm, extra=0, can_delete=True, min_num=1, validate_min=True, max_num=50, validate_max=True, absolute_max=50)
ExternalSet = formset_factory(CompletionExternalForm, extra=0, can_delete=True, max_num=50, validate_max=True, absolute_max=50)
StockSet = formset_factory(CompletionStockForm, extra=0, can_delete=True, max_num=50, validate_max=True, absolute_max=50)

def can_edit(user):
    return is_tehsfera_admin(user) or user.has_perm("crm.change_crmorder")

def revision(order):
    data = {"order": [order.status, str(order.updated_at), order.employee_id, str(order.agreed_price), order.finance_repair_id],
        "works": list(order.work_items.order_by("pk").values("id", "name", "quantity", "unit_price", "comment")),
        "external": list(order.external_parts.order_by("pk").values("id", "name", "cost", "is_active", "updated_at")),
        "stock": list(order.part_usages.order_by("pk").values("id", "part_item_id", "status", "unit_cost_snapshot"))}
    return hashlib.sha256(json.dumps(data, default=str, sort_keys=True).encode()).hexdigest()

def make_token(order, user):
    return signing.dumps({"order":order.pk, "user":user.pk, "key":str(uuid4()), "revision":revision(order)}, salt=SALT)

def bound_forms(order, user, data=None):
    initial = [{"part_id":p.pk, "name":p.name, "cost":p.cost} for p in order.external_parts.filter(is_active=True)]
    return {
        "completion_form": CompletionForm(data, order=order, initial={"token":make_token(order, user)}),
        "workset": WorkSet(data, instance=order, prefix="works"),
        "externalset": ExternalSet(data, initial=initial, prefix="external", form_kwargs={"order":order}),
        "stockset": StockSet(data, prefix="stock"),
    }

def completion_response(request, order, *, data=None, error="", status=200):
    context = {"order":order, "can_complete_edit":can_edit(request.user), "completion_error":error,
        "installed_parts": order.part_usages.filter(status="installed").select_related("part_item__receipt__part"),
        **bound_forms(order, request.user, data)}
    fragment = request.headers.get("HX-Request") == "true"
    response = render(request, "crm/partials/completion_dialog.html" if fragment else "crm/completion_page.html", context, status=status)
    if fragment:
        response["HX-Retarget"] = "#crm-completion-host"
        response["HX-Reswap"] = "innerHTML"
    return response

@transaction.atomic
def complete_repair(order_id, user, data):
    order = get_object_or_404(orders_for_user(user).select_for_update(of=("self",)), pk=order_id)
    if not (is_tehsfera_admin(user) or user.has_perm("crm.change_order_status")) or not can_edit(user):
        raise PermissionDenied
    try:
        token = signing.loads(data.get("token", ""), salt=SALT, max_age=7200)
        key = UUID(token["key"])
    except (signing.BadSignature, KeyError, ValueError, TypeError):
        raise ValidationError("Форма устарела. Откройте завершение ремонта заново.")
    if token.get("order") != order.pk or token.get("user") != user.pk:
        raise PermissionDenied
    fingerprint = hashlib.sha256(json.dumps(sorted((k, v) for k, v in data.lists() if k != "csrfmiddlewaretoken"), sort_keys=True).encode()).hexdigest()
    previous = order.events.filter(operation_key=key).first()
    if previous:
        if previous.author_id != user.pk or previous.new_value != fingerprint:
            raise ValidationError("Этот запрос уже выполнен с другими данными. Обновите карточку.")
        return order
    if order.is_quick or hasattr(order, "annulment") or CRMOrder.Status.READY not in order.allowed_next_statuses:
        raise ValidationError("Переход в «Готово к выдаче» сейчас недоступен.")
    list(order.work_items.select_for_update())
    list(order.external_parts.select_for_update())
    if token.get("revision") != revision(order):
        raise ValidationError("Ремонт изменился в другой вкладке. Ваш ввод сохранён; проверьте актуальную карточку и откройте новое завершение.")
    forms_ = bound_forms(order, user, data)
    if not all([f.is_valid() for f in forms_.values()]):
        raise ValidationError("Проверьте выполненные работы и запчасти в форме.")
    main, works, external, stock = [forms_[k] for k in ("completion_form", "workset", "externalset", "stockset")]
    if works.initial_form_count() != order.work_items.count() or any(f.cleaned_data.get("id") and f.instance.pk != f.cleaned_data["id"].pk for f in works.forms):
        raise ValidationError("Список существующих работ изменён некорректно.")
    work_ids = [str(f.cleaned_data["id"].pk) for f in works.forms if f.cleaned_data.get("id")]
    external_ids = [f.cleaned_data["part_id"].pk for f in external.forms if f.cleaned_data.get("part_id")]
    if len(set(work_ids)) != len(work_ids) or set(work_ids) != {str(pk) for pk in order.work_items.values_list("pk", flat=True)}:
        raise ValidationError("Список существующих работ изменён некорректно.")
    if len(set(external_ids)) != len(external_ids) or set(external_ids) != set(order.external_parts.filter(is_active=True).values_list("pk", flat=True)):
        raise ValidationError("Список существующих запчастей изменён некорректно.")
    selected = [f.cleaned_data["part_item"] for f in stock if f.cleaned_data and not f.cleaned_data.get("DELETE")]
    if len({item.pk for item in selected}) != len(selected):
        raise ValidationError("Один складской экземпляр нельзя добавить дважды.")
    remaining_external = [f for f in external if f.cleaned_data and not f.cleaned_data.get("DELETE")]
    removals = main.cleaned_data["remove_stock"]
    manual_cost = bool(order.finance_repair_id and order.finance_repair.manual_part_cost)
    has_parts = bool(selected or remaining_external or order.part_usages.filter(status="installed").exclude(pk__in=removals).exists() or manual_cost)
    if not has_parts and not main.cleaned_data["no_parts"]:
        raise ValidationError("Добавьте запчасть или подтвердите ремонт без использования запчастей.")
    if has_parts and main.cleaned_data["no_parts"]:
        raise ValidationError("В ремонте указаны запчасти. Снимите подтверждение ремонта без запчастей.")
    if order.finance_repair_id and (selected or removals.exists() or external.has_changed()):
        repair = order.finance_repair
        periods = list(PayrollPeriod.objects.select_for_update().filter(organization_id=order.organization_id, start_date__lte=repair.date, end_date__gte=repair.date))
        if any(p.status == "closed" for p in periods) or PayrollRepairSnapshot.objects.filter(repair=repair).exists():
            raise ValidationError("Нельзя менять себестоимость закрытого расчётного периода.")
    changed = works.save(commit=False)
    for work in works.deleted_objects:
        add_event(order, CRMEvent.Type.WORK, f"Удалена работа «{work.name}».", user, work.total, "")
        work.delete()
    for work in changed:
        new = work.pk is None
        work.order = order;work.full_clean();work.save()
        add_event(order, CRMEvent.Type.WORK, f"{'Добавлена' if new else 'Изменена'} работа «{work.name}» на {work.total} BYN.", user, "", work.total)
    for usage in removals.order_by("pk"):
        return_part(usage, user)
    for item in sorted(selected, key=lambda item:item.pk):
        install_part(order, item.pk, user)
    for form in external:
        row = form.cleaned_data
        if not row: continue
        part = row.get("part_id")
        if row.get("DELETE"):
            if part: save_external_part(order, author=user, part_id=part.pk, remove=True)
        elif not part or part.name != row["name"] or part.cost != row["cost"]:
            save_external_part(order, author=user, part_id=part.pk if part else None, name=row["name"], cost=row["cost"])
    order.refresh_from_db()
    change_status(order, CRMOrder.Status.READY, user)
    event = add_event(order, CRMEvent.Type.WORK, "Ремонт завершён без использования запчастей." if not has_parts else "Завершение ремонта подтверждено.", user, "", fingerprint)
    event.operation_key = key;event.save(update_fields=["operation_key"])
    return order

@crm_permission_required("crm.change_order_status")
def completion_view(request, pk):
    order = get_object_or_404(orders_for_user(request.user), pk=pk)
    if request.method == "POST":
        try:
            complete_repair(pk, request.user, request.POST)
        except (PermissionDenied, Http404):
            raise
        except Exception as exc:
            if isinstance(exc, ValidationError):
                error = " ".join(exc.messages)
            elif isinstance(exc, PartItem.DoesNotExist):
                error = "Складская деталь уже недоступна. Выберите другую."
            else:
                logging.getLogger(__name__).exception("Repair completion rolled back for order %s", pk)
                error = "Не удалось сохранить завершение. Все изменения отменены, введённые значения сохранены в форме. Повторите попытку."
            order.refresh_from_db()
            return completion_response(request, order, data=request.POST, error=error, status=422)
        response = redirect("crm:order_detail", pk=pk)
        if request.headers.get("HX-Request") == "true":
            response.status_code = 200
            response["HX-Redirect"] = reverse("crm:order_detail", args=[pk])
        return response
    if request.method != "GET": return HttpResponseNotAllowed(["GET", "POST"])
    if CRMOrder.Status.READY not in order.allowed_next_statuses:
        raise PermissionDenied
    return completion_response(request, order)
