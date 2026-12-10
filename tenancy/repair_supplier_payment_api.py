"""Idempotent tenant supplier payments through the existing Django form and service."""

import hashlib
import json
from decimal import Decimal
from uuid import UUID, uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from finance.models import Supplier, SupplierPayment

from .models import Organization, RepairSupplierPaymentOperation
from .stock_forms import TenantSupplierPaymentForm
from .stock_services import create_supplier_payment, require_purchasing


TOKEN_SALT = "repair-react-supplier-payment-v1"
FORM_FIELDS = frozenset({"date", "amount", "payment_method", "comment", "token"})


def payment_operation_available():
    """Do not expose payment writes until migration 0024 is installed."""
    with connection.cursor() as cursor:
        return RepairSupplierPaymentOperation._meta.db_table in connection.introspection.table_names(cursor)


def _supplier(request, supplier_pk):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_purchasing(request)
    supplier = Supplier.objects.filter(pk=supplier_pk, organization=request.organization).first()
    if supplier is None:
        raise Http404
    return supplier


def _key(raw, request, supplier):
    try:
        payload = signing.loads(raw, salt=TOKEN_SALT)
        if not isinstance(payload, dict) or any((
            payload.get("organization") != request.organization.pk,
            payload.get("user") != request.user.pk,
            payload.get("supplier") != supplier.pk,
            payload.get("action") != "supplier_payment_create",
        )):
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
        raise ValidationError("Форма оплаты относится к другому пользователю или поставщику. Откройте её снова.")


def _digest(supplier, values):
    canonical = {
        "supplier": supplier.pk,
        "date": values["date"].isoformat(),
        "amount": str(values["amount"].quantize(Decimal("0.01"))),
        "payment_method": values["payment_method"],
        "comment": values["comment"],
    }
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _errors(form):
    return {name: [str(message) for message in messages] for name, messages in form.errors.items()}


def _payment_json(payment):
    return {
        "id": payment.pk,
        "date": payment.date.isoformat(),
        "amount": str(payment.amount),
        "payment_method": payment.payment_method,
    }


@never_cache
@require_GET
def options(request, slug, supplier_pk):
    _supplier(request, supplier_pk)
    if not payment_operation_available():
        return JsonResponse({"error": "Оплата станет доступна после обновления схемы мастерской."}, status=503)
    form = TenantSupplierPaymentForm()
    return JsonResponse({
        "token": signing.dumps({
            "organization": request.organization.pk,
            "user": request.user.pk,
            "supplier": supplier_pk,
            "action": "supplier_payment_create",
            "key": str(uuid4()),
        }, salt=TOKEN_SALT),
        "date": form.fields["date"].initial.isoformat(),
        "payment_method": SupplierPayment._meta.get_field("payment_method").default,
        "methods": [{"value": value, "label": label} for value, label in SupplierPayment.Method.choices],
    })


@never_cache
@require_POST
def create(request, slug, supplier_pk):
    supplier = _supplier(request, supplier_pk)
    if not payment_operation_available():
        return JsonResponse({"error": "Оплата станет доступна после обновления схемы мастерской."}, status=503)
    if set(request.POST) - FORM_FIELDS or any(len(request.POST.getlist(name)) != 1 for name in request.POST):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    try:
        key = _key(request.POST.get("token", ""), request, supplier)
    except ValidationError as exc:
        return JsonResponse({"errors": {"token": exc.messages}}, status=400)
    form = TenantSupplierPaymentForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"errors": _errors(form)}, status=400)
    digest = _digest(supplier, form.cleaned_data)

    try:
        with transaction.atomic():
            locked = Supplier.objects.select_for_update().filter(
                pk=supplier.pk, organization=request.organization,
            ).first()
            if locked is None:
                raise Http404
            previous = RepairSupplierPaymentOperation.objects.select_related("payment").filter(
                organization=request.organization, operation_key=key,
            ).first()
            if previous is not None:
                if previous.user_id != request.user.pk or previous.request_digest != digest:
                    return JsonResponse({"error": "Ключ операции уже использован для других данных."}, status=409)
                payment = previous.payment
                if payment.organization_id != request.organization.pk or payment.supplier_id != supplier.pk:
                    raise Http404
                return JsonResponse({"payment": _payment_json(payment), "created": False})
            payment = create_supplier_payment(request, form.cleaned_data, supplier.pk)
            RepairSupplierPaymentOperation.objects.create(
                organization=request.organization, operation_key=key,
                user=request.user, payment=payment, request_digest=digest,
            )
    except ValidationError as exc:
        return JsonResponse({"errors": {"__all__": exc.messages}}, status=400)
    except IntegrityError:
        return JsonResponse({"error": "Платёж уже обрабатывается. Повторите отправку с тем же ключом."}, status=409)
    return JsonResponse({"payment": _payment_json(payment), "created": True}, status=201)
