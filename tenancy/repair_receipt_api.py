"""Tenant receipt entry points for the repair React CRM."""

import hashlib
import json
from uuid import UUID, uuid4

from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from finance.models import StockReceipt, Supplier

from .models import Organization, StockReceiptCorrection, StockReceiptSubmission
from .stock_forms import TenantReceiptForm, TenantReceiptMetadataForm
from .stock_receipt_correction_services import (
    correction_blocker, correct_receipt, receipt_corrections_available, receipt_corrections_writable,
)
from .stock_services import create_receipt, receipt_hash_column_available, receipt_request_hash, require_stock_receipt


TOKEN_SALT = "repair-react-stock-receipt-v1"


def _access(request):
    if not getattr(settings, "REPAIR_REACT_RECEIPTS_ENABLED", True) or not receipt_hash_column_available():
        raise Http404
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_stock_receipt(request)


def _token(request):
    return signing.dumps({
        "organization": request.organization.pk, "user": request.user.pk,
        "action": "stock_receipt", "key": str(uuid4()),
    }, salt=TOKEN_SALT)


def _verified_key(raw, request):
    try:
        payload = signing.loads(raw, salt=TOKEN_SALT, max_age=7200)
        if not isinstance(payload, dict) or (payload.get("organization") != request.organization.pk
                or payload.get("user") != request.user.pk or payload.get("action") != "stock_receipt"):
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
        raise ValidationError("Форма поступления устарела или относится к другой мастерской. Откройте её снова.")


def _correction_token(request, receipt_id):
    return signing.dumps({
        "organization": request.organization.pk, "user": request.user.pk,
        "action": "stock_receipt_correction", "receipt": receipt_id, "key": str(uuid4()),
    }, salt=TOKEN_SALT)


def _verified_correction_key(raw, request, receipt_id):
    try:
        payload = signing.loads(raw, salt=TOKEN_SALT, max_age=7200)
        if not isinstance(payload, dict) or (payload.get("organization") != request.organization.pk
                or payload.get("user") != request.user.pk or payload.get("receipt") != receipt_id
                or payload.get("action") != "stock_receipt_correction"):
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
        raise ValidationError("Форма корректировки устарела. Откройте поступление снова.")


def _errors(form):
    return {name: [str(message) for message in messages] for name, messages in form.errors.items()}


def _receipt_json(receipt):
    return {
        "id": receipt.pk, "part": receipt.part.name, "supplier": receipt.supplier.name,
        "part_name": receipt.part.name, "supplier_id": receipt.supplier_id,
        "quantity": receipt.quantity, "unit_cost": str(receipt.unit_cost),
        "date": receipt.date.isoformat(),
    }


def _metadata_revision(receipt):
    fields = {
        "supplier": receipt.supplier_id, "part": receipt.part_id, "part_name": receipt.part.name,
        "quantity": receipt.quantity, "unit_cost": str(receipt.unit_cost),
        "date": receipt.date.isoformat(), "warranty_days": receipt.warranty_days,
        "order_number": receipt.order_number, "comment": receipt.comment,
    }
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _metadata_json(receipt):
    return {
        "id": receipt.pk, "part": receipt.part.name, "supplier": receipt.supplier.name,
        "part_name": receipt.part.name, "supplier_id": receipt.supplier_id,
        "quantity": receipt.quantity, "unit_cost": str(receipt.unit_cost),
        "date": receipt.date.isoformat(), "warranty_days": receipt.warranty_days,
        "order_number": receipt.order_number, "comment": receipt.comment,
        "revision": _metadata_revision(receipt),
    }


@never_cache
@require_GET
def options(request, slug):
    _access(request)
    query = request.GET.get("q", "").strip()
    if len(query) > 120:
        return JsonResponse({"error": "Слишком длинный поиск поставщика."}, status=400)
    rows = Supplier.objects.filter(organization=request.organization, is_active=True)
    if query:
        rows = rows.filter(name__icontains=query)
    rows = list(rows.order_by("name", "pk")[:31])
    return JsonResponse({
        "token": _token(request), "date": timezone.localdate().isoformat(),
        "suppliers": [{"id": row.pk, "name": row.name} for row in rows[:30]],
        "has_more": len(rows) > 30,
    })


@never_cache
@require_POST
def create(request, slug):
    _access(request)
    allowed = set(TenantReceiptForm.base_fields) - {"operation_key"}
    allowed.add("token")
    if not set(request.POST).issubset(allowed) or any(len(request.POST.getlist(name)) != 1 for name in request.POST):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    try:
        key = _verified_key(request.POST.get("token", ""), request)
    except ValidationError as exc:
        return JsonResponse({"errors": {"token": exc.messages}}, status=400)
    data = request.POST.copy()
    data.pop("token", None)
    data["operation_key"] = str(key)
    try:
        with transaction.atomic():
            organization = Organization.objects.select_for_update().filter(
                pk=request.organization.pk, is_active=True,
                business_type=Organization.BusinessType.DEVICE_REPAIR,
            ).first()
            if organization is None:
                raise Http404
            previous = StockReceiptSubmission.objects.select_related(
                "receipt__part", "receipt__supplier",
            ).filter(organization=organization, key=key).first()
            form = TenantReceiptForm(data, organization=organization)
            if previous:
                # A supplier may have been deactivated after the original receipt.
                # Validate its tenant, but do not require it still be selectable for new receipts.
                form.fields["supplier"].queryset = Supplier.objects.filter(organization=organization)
            if not form.is_valid():
                return JsonResponse({"errors": _errors(form)}, status=400)
            values = form.cleaned_data
            request_hash = receipt_request_hash(values)
            if previous:
                if previous.request_hash is None:
                    return JsonResponse({"error": "Исходные данные старого поступления неизвестны. Откройте новую форму."}, status=409)
                if previous.request_hash != request_hash:
                    return JsonResponse({"error": "Этот ключ уже использован для другого поступления."}, status=409)
                return JsonResponse({"receipt": _receipt_json(previous.receipt), "created": False})
            try:
                receipt = create_receipt(request, values)
            except ValidationError as exc:
                return JsonResponse({"errors": {"__all__": exc.messages}}, status=400)
    except DatabaseError:
        return JsonResponse({"error": "Не удалось сохранить поступление. Повторите попытку."}, status=500)
    return JsonResponse({"receipt": _receipt_json(receipt), "created": True}, status=201)


@never_cache
def metadata(request, slug, pk):
    """Edit non-financial receipt details with a row lock and optimistic revision."""
    _access(request)
    if request.method not in {"GET", "POST"}:
        return JsonResponse({"error": "Метод не поддерживается."}, status=405)
    if request.method == "GET":
        receipt = StockReceipt.objects.filter(
            pk=pk, organization=request.organization,
            supplier__organization=request.organization, part__organization=request.organization,
        ).select_related("supplier", "part").first()
        if receipt is None:
            raise Http404
        blocker = correction_blocker(receipt)
        return JsonResponse({
            "receipt": _metadata_json(receipt),
            "correction": {"allowed": not blocker, "reason": blocker,
                           "token": _correction_token(request, pk) if not blocker else None},
        })
    allowed = set(TenantReceiptMetadataForm.base_fields) | {"revision"}
    if set(request.POST) != allowed or any(len(request.POST.getlist(name)) != 1 for name in allowed):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    form = TenantReceiptMetadataForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"errors": _errors(form)}, status=400)
    try:
        with transaction.atomic():
            receipt = StockReceipt.objects.select_for_update().filter(
                pk=pk, organization=request.organization,
                supplier__organization=request.organization, part__organization=request.organization,
            ).select_related("supplier", "part").first()
            if receipt is None:
                raise Http404
            if receipt_corrections_available() and StockReceiptCorrection.objects.filter(original_receipt=receipt).exists():
                return JsonResponse({"error": "Исходная партия уже исправлена. Откройте актуальное поступление."}, status=409)
            values = form.cleaned_data
            desired = {name: values[name] for name in TenantReceiptMetadataForm.base_fields}
            current = {name: getattr(receipt, name) for name in desired}
            if current != desired and request.POST["revision"] != _metadata_revision(receipt):
                return JsonResponse({"error": "Поступление уже изменено. Обновите данные перед повторной правкой."}, status=409)
            if current != desired:
                for name, value in desired.items():
                    setattr(receipt, name, value)
                receipt.save(update_fields=list(desired))
            return JsonResponse({"receipt": _metadata_json(receipt), "changed": current != desired})
    except DatabaseError:
        return JsonResponse({"error": "Не удалось сохранить исправление поступления."}, status=500)


@never_cache
@require_POST
def correct(request, slug, pk):
    _access(request)
    if not receipt_corrections_writable():
        return JsonResponse({"error": "Корректировки поступлений недоступны: схема базы не обновлена. Обратитесь к администратору."}, status=409)
    allowed = (set(TenantReceiptForm.base_fields) - {"operation_key"}) | {"token", "revision"}
    if set(request.POST) != allowed or any(len(request.POST.getlist(name)) != 1 for name in allowed):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    try:
        key = _verified_correction_key(request.POST["token"], request, pk)
    except ValidationError as exc:
        return JsonResponse({"errors": {"token": exc.messages}}, status=400)
    data = request.POST.copy()
    for name in ("token", "revision"):
        data.pop(name)
    data["operation_key"] = str(key)
    form = TenantReceiptForm(data, organization=request.organization)
    if StockReceiptCorrection.objects.filter(organization=request.organization, operation_key=key).exists():
        form.fields["supplier"].queryset = Supplier.objects.filter(organization=request.organization)
    if not form.is_valid():
        return JsonResponse({"errors": _errors(form)}, status=400)
    order_number = form.cleaned_data["order_number"]
    try:
        replacement, created = correct_receipt(
            request, source_id=pk, values=form.cleaned_data, order_number=order_number,
            revision=request.POST["revision"], current_revision=_metadata_revision,
        )
    except ValidationError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=409)
    except DatabaseError:
        return JsonResponse({"error": "Не удалось исправить поступление. Повторите запрос с тем же ключом."}, status=500)
    return JsonResponse({"receipt": _metadata_json(replacement), "created": created}, status=201 if created else 200)
