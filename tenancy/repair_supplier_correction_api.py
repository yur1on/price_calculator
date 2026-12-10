"""Read and create supplier payment accounting corrections; no cash movement."""

from uuid import UUID, uuid4

from django import forms
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from finance.models import Supplier, SupplierPayment

from .models import Organization
from .supplier_payment_correction_services import (
    CorrectionConflict, correct_supplier_payment,
    effective_supplier_payment_amount, require_correction_owner,
    supplier_corrections_available,
)


TOKEN_SALT = "repair-supplier-payment-correction-v1"
FORM_FIELDS = frozenset({"token", "expected_amount", "signed_delta", "reason"})


class CorrectionForm(forms.Form):
    expected_amount = forms.DecimalField(max_digits=12, decimal_places=2, min_value=0)
    signed_delta = forms.DecimalField(max_digits=12, decimal_places=2)
    reason = forms.CharField(max_length=2000, strip=True)


def _payment(request, supplier_pk, payment_pk):
    require_correction_owner(
        organization=request.organization, user=request.user, member=request.tenant.member,
    )
    supplier = Supplier.objects.filter(
        pk=supplier_pk, organization=request.organization,
    ).first()
    if supplier is None:
        raise Http404
    payment = SupplierPayment.objects.filter(
        pk=payment_pk, organization=request.organization, supplier=supplier,
    ).first()
    if payment is None or (
        payment.receipt_id and payment.receipt.organization_id != request.organization.pk
    ):
        raise Http404
    return payment


def _operation_key(token, request, supplier_pk, payment_pk):
    try:
        payload = signing.loads(token, salt=TOKEN_SALT)
        if not isinstance(payload, dict) or any((
            payload.get("organization") != request.organization.pk,
            payload.get("user") != request.user.pk,
            payload.get("supplier") != supplier_pk,
            payload.get("payment") != payment_pk,
            payload.get("action") != "supplier_payment_correction",
        )):
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, ValueError, TypeError, KeyError, AttributeError):
        raise ValidationError("Форма исправления относится к другому пользователю или платежу.")


def _payload(row, effective_amount):
    return {
        "id": row.pk, "payment_id": row.payment_id,
        "original_date": row.payment.date.isoformat(),
        "effective_date": row.effective_date.isoformat(),
        "signed_delta": str(row.signed_delta),
        "reason": row.reason, "effective_amount": str(effective_amount),
    }


@never_cache
@require_GET
def options(request, slug, supplier_pk, payment_pk):
    payment = _payment(request, supplier_pk, payment_pk)
    if not supplier_corrections_available():
        return JsonResponse({"error": "Исправления оплат станут доступны после обновления схемы."}, status=503)
    return JsonResponse({
        "payment_id": payment.pk,
        "original_date": payment.date.isoformat(),
        "original_amount": str(payment.amount),
        "effective_amount": str(effective_supplier_payment_amount(
            payment, organization=request.organization,
        )),
        "token": signing.dumps({
            "organization": request.organization.pk,
            "user": request.user.pk,
            "supplier": supplier_pk,
            "payment": payment_pk,
            "action": "supplier_payment_correction",
            "key": str(uuid4()),
        }, salt=TOKEN_SALT),
    })


@never_cache
@require_POST
def create(request, slug, supplier_pk, payment_pk):
    _payment(request, supplier_pk, payment_pk)
    if not supplier_corrections_available():
        return JsonResponse({"error": "Исправления оплат станут доступны после обновления схемы."}, status=503)
    if set(request.POST) - FORM_FIELDS or any(len(request.POST.getlist(name)) != 1 for name in request.POST):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    try:
        key = _operation_key(request.POST.get("token", ""), request, supplier_pk, payment_pk)
    except ValidationError as exc:
        return JsonResponse({"errors": {"token": exc.messages}}, status=400)
    form = CorrectionForm(request.POST)
    if not form.is_valid():
        return JsonResponse({
            "errors": {name: [str(message) for message in messages]
                       for name, messages in form.errors.items()},
        }, status=400)
    try:
        row, created, effective = correct_supplier_payment(
            organization=request.organization, user=request.user,
            member=request.tenant.member, supplier_id=supplier_pk, payment_id=payment_pk,
            expected_amount=form.cleaned_data["expected_amount"],
            signed_delta=form.cleaned_data["signed_delta"],
            reason=form.cleaned_data["reason"], operation_key=key,
        )
    except CorrectionConflict as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    except ValidationError as exc:
        if hasattr(exc, "message_dict"):
            return JsonResponse({"errors": exc.message_dict}, status=400)
        return JsonResponse({"errors": {"__all__": exc.messages}}, status=400)
    except IntegrityError:
        return JsonResponse({"error": "Исправление обрабатывается. Повторите запрос с тем же ключом."}, status=409)
    row.payment = SupplierPayment.objects.only("id", "date").get(pk=row.payment_id)
    return JsonResponse({"correction": _payload(row, effective), "created": created},
                        status=201 if created else 200)
