"""Tenant document settings and warranty terms for the repair React settings page."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from decimal import Decimal
from types import SimpleNamespace

from crm.document_context import document_contact_context

from crm.models import CRMDocumentSettings, CRMWarrantyTerm

from .document_forms import TenantDocumentSettingsForm
from .document_services import effective_document_contacts, save_document_settings
from .models import Organization
from .order_services import orders_for_organization
from .repair_settings_api import _access, _errors
from .settings_forms import TenantWarrantyTermForm
from .settings_services import save_warranty_term


DOCUMENT_FIELDS = set(TenantDocumentSettingsForm.Meta.fields)
TERM_FIELDS = set(TenantWarrantyTermForm.Meta.fields)
PREVIEW_TYPES = {"receipt": "crm/documents/tenant_receipt.html",
                 "act": "crm/documents/tenant_act.html",
                 "warranty": "crm/documents/tenant_warranty.html"}
PREVIEW_TITLES = {"receipt": "Квитанция", "act": "Акт", "warranty": "Гарантийный талон"}


def _values(configuration, organization):
    return {
        field: getattr(configuration, field) if configuration else (
            organization.name if field == "workshop_name" else ""
        ) for field in TenantDocumentSettingsForm.Meta.fields
    }


def _term_values(term):
    return {"id": term.pk, **{field: getattr(term, field) for field in TenantWarrantyTermForm.Meta.fields}}


def _preview_orders(organization):
    orders = orders_for_organization(organization).order_by("-pk").values(
        "pk", "number", "device__brand", "device__model", "device__device_type",
    )[:20]
    result = []
    for order in orders:
        kwargs = {"slug": organization.slug, "pk": order["pk"]}
        device = " ".join(filter(None, (order["device__brand"], order["device__model"])))
        result.append({
            "id": order["pk"], "number": order["number"], "device": device or order["device__device_type"],
            "receipt_url": reverse("tenant_crm:receipt", kwargs=kwargs),
            "act_url": reverse("tenant_crm:act", kwargs=kwargs),
            "warranty_url": reverse("tenant_crm:warranty", kwargs=kwargs),
        })
    return result


def _payload(organization):
    configuration = CRMDocumentSettings.for_organization(organization)
    return {
        "documents": _values(configuration, organization),
        "configured": configuration is not None,
        "warranty_terms": [_term_values(term) for term in CRMWarrantyTerm.objects.filter(organization=organization)],
        "preview_orders": _preview_orders(organization),
    }


def _strict_fields(request, allowed, optional=frozenset()):
    submitted = set(request.POST)
    return (submitted <= allowed and allowed - optional <= submitted
            and all(len(request.POST.getlist(field)) == 1 for field in submitted)
            and not request.FILES)


class _DemoRelated:
    def __init__(self, items):
        self.items = items

    def all(self):
        return self.items


def _demo_order():
    """Plain in-memory objects: no client or order query can enter the preview."""
    now = timezone.now()
    work = SimpleNamespace(name="Демонстрационная работа", comment="", quantity=1,
                           unit_price=Decimal("120.00"), total=Decimal("120.00"))
    return SimpleNamespace(
        pk=0, number="ДЕМО-001", accepted_at=now, issued_at=now,
        client=SimpleNamespace(name="Демонстрационный клиент", phone="+375 00 000-00-00"),
        device=SimpleNamespace(display_name="Демонстрационное устройство", device_type="Смартфон",
                               imei="", serial_number="", condition="", included_items=""),
        employee=SimpleNamespace(name="Демонстрационный мастер"),
        issue_description="Демонстрационное описание неисправности",
        condition_on_intake="", accessories_on_intake="", agreed_price=Decimal("120.00"),
        final_price=Decimal("120.00"), works_total=Decimal("120.00"),
        diagnostic_result="Демонстрационный результат ремонта",
        work_items=_DemoRelated([work]), part_usages=_DemoRelated([]),
        warranty_days=30, warranty_started_at=now,
        warranty_until=now + timezone.timedelta(days=30),
    )


@never_cache
@require_GET
def detail(request, slug):
    _access(request)
    return JsonResponse(_payload(request.organization))


@never_cache
@require_POST
def preview(request, slug):
    _access(request)
    if (not _strict_fields(request, DOCUMENT_FIELDS | {"document_type"})
            or request.POST.get("document_type") not in PREVIEW_TYPES
            or any(len(request.POST[field]) > 20000 for field in DOCUMENT_FIELDS)):
        return JsonResponse({"error": "Некорректные параметры предпросмотра."}, status=400)
    document_type = request.POST["document_type"]
    configuration = CRMDocumentSettings(
        organization=request.organization,
        **{field: request.POST[field] for field in DOCUMENT_FIELDS},
    )
    contacts = effective_document_contacts(configuration, request.organization)
    configuration.address = contacts["address"]
    configuration.phone = contacts["phone"]
    html = render_to_string("crm/documents/tenant_preview.html", {
        "source_template": PREVIEW_TYPES[document_type],
        "order": _demo_order(), "settings": configuration,
        "document_title": PREVIEW_TITLES[document_type], "organization_logo": None,
        "auto_print": False, "request": request,
        **document_contact_context(configuration, request),
    }, request=request)
    return JsonResponse({"html": html, "demo": True})


@never_cache
@require_POST
def update_documents(request, slug):
    _access(request)
    if not _strict_fields(request, DOCUMENT_FIELDS):
        return JsonResponse({"error": "Форма содержит неизвестные, отсутствующие или повторяющиеся поля."}, status=400)
    with transaction.atomic():
        organization = Organization.objects.select_for_update().get(pk=request.organization.pk)
        configuration = CRMDocumentSettings.for_organization(organization)
        form = TenantDocumentSettingsForm(request.POST, instance=configuration, organization=organization)
        if not form.is_valid():
            return JsonResponse({"errors": _errors(form)}, status=400)
        try:
            saved = save_document_settings(
                organization=organization, user=request.user, member=request.tenant.member, form=form,
            )
        except ValidationError as exc:
            return JsonResponse({"errors": exc.message_dict if hasattr(exc, "message_dict") else {"__all__": exc.messages}}, status=400)
    return JsonResponse({"documents": _values(saved, organization)})


@never_cache
@require_POST
def save_term(request, slug, term_id=None):
    _access(request)
    if not _strict_fields(request, TERM_FIELDS, {"is_default", "is_active", "sort_order"}):
        return JsonResponse({"error": "Форма содержит неизвестные, отсутствующие или повторяющиеся поля."}, status=400)
    with transaction.atomic():
        organization = Organization.objects.select_for_update().get(pk=request.organization.pk)
        term = None
        if term_id is not None:
            term = CRMWarrantyTerm.objects.select_for_update().filter(pk=term_id, organization=organization).first()
            if term is None:
                from django.http import Http404
                raise Http404
        form = TenantWarrantyTermForm(request.POST, instance=term)
        if not form.is_valid():
            return JsonResponse({"errors": _errors(form)}, status=400)
        if term_id is None:
            prior = CRMWarrantyTerm.objects.filter(organization=organization, days=form.cleaned_data["days"]).first()
            if prior is not None:
                if all(getattr(prior, field) == form.cleaned_data[field] for field in TERM_FIELDS):
                    return JsonResponse({"term": _term_values(prior), "replayed": True})
                return JsonResponse({"errors": {"days": ["Такой срок гарантии уже существует."]}}, status=400)
        try:
            saved = save_warranty_term(
                organization=organization, user=request.user, member=request.tenant.member,
                form=form, term_id=term_id,
            )
        except ValidationError as exc:
            return JsonResponse({"errors": exc.message_dict if hasattr(exc, "message_dict") else {"__all__": exc.messages}}, status=400)
    return JsonResponse({"term": _term_values(saved)})
