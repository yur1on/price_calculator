"""Tenant-scoped React intake endpoints backed by the existing Django form and service."""

from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core import signing
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.core.paginator import EmptyPage, Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from crm.models import CRMClient, CRMDevice, CRMEvent, CRMOrder

from .document_services import require_document_owner
from .intake_forms import TenantIntakeForm
from .intake_services import FORBIDDEN_RELATIONS, create_order_for_organization, require_intake_create
from .models import Organization, OrganizationMember
from .work_policy_services import repair_tasks_enabled, new_repair_enabled
from .repair_react_views import _repair_context


TOKEN_SALT = "repair-react-intake-v1"


def _intake_access(request):
    _repair_context(request)
    require_intake_create(request.organization, request.user, request.tenant.member)


def _zone(organization):
    try:
        return ZoneInfo(organization.time_zone)
    except ZoneInfoNotFoundError:
        return timezone.get_default_timezone()


def _form_errors(form):
    return {name: [str(message) for message in messages] for name, messages in form.errors.items()}


def _page_number(request):
    raw = request.GET.get("page", "1")
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 8 or int(raw) < 1:
        return None
    return int(raw)


@never_cache
@require_GET
def intake_options(request, slug):
    _intake_access(request)
    form = TenantIntakeForm(organization=request.organization, include_device_map=False)
    assignees = form.fields["assignee"].queryset.select_related("user", "employee")
    return JsonResponse({
        "timezone": str(_zone(request.organization)),
        "work_policy_version": 2 if repair_tasks_enabled(request.organization) else 1,
        "new_repair_enabled": new_repair_enabled(request.organization),
        "token": signing.dumps({
            "organization": request.organization.pk,
            "user": request.user.pk,
            "key": str(uuid4()),
        }, salt=TOKEN_SALT),
        "device_types": [{"name": item.name} for item in form.device_types],
        "brands": [{"id": item.pk, "name": item.name} for item in form.brands],
        "device_models": [{"brand_id": item.brand_id, "name": item.name} for item in form.device_models],
        "issue_hints": list(form.fields["issue_hint"].queryset.values("id", "name", "text")),
        "warranty_terms": [{"days": item.days, "label": str(item)} for item in form.warranty_terms],
        "default_warranty_days": form.fields["warranty_days"].initial,
        "assignees": [{"id": item.pk, "label": form.fields["assignee"].label_from_instance(item)} for item in assignees],
        "order_types": [{"value": value, "label": label} for value, label in CRMOrder.Type.choices],
        "react_orders_url": reverse("tenant_crm:repair_react_orders", kwargs={"slug": slug}),
    })


@never_cache
@require_GET
def intake_clients(request, slug):
    _intake_access(request)
    query = request.GET.get("q", "").strip()
    if len(query) < 2 or len(query) > 160:
        return JsonResponse({"error": "Для поиска укажите от 2 до 160 символов."}, status=400)
    digits = "".join(char for char in query if char.isdigit())
    condition = Q(name__icontains=query) | Q(phone__icontains=query)
    if digits:
        condition |= Q(normalized_phone__icontains=digits)
    clients = CRMClient.objects.filter(organization=request.organization).filter(condition).order_by("name", "pk")[:20]
    return JsonResponse({"clients": [{"id": row.pk, "name": row.name, "phone": row.phone} for row in clients]})


@never_cache
@require_GET
def intake_client_devices(request, slug, client_id):
    _intake_access(request)
    if not CRMClient.objects.filter(pk=client_id, organization=request.organization).exists():
        raise Http404
    page_number = _page_number(request)
    if page_number is None:
        return JsonResponse({"error": "Неверный номер страницы."}, status=400)
    pages = Paginator(CRMDevice.objects.filter(
        client_id=client_id, client__organization=request.organization,
    ).order_by("-updated_at", "-pk"), 50)
    try:
        page = pages.page(page_number)
    except EmptyPage:
        return JsonResponse({"error": "Страница не найдена."}, status=400)
    return JsonResponse({
        "devices": [{"id": row.pk, "label": row.display_name, "device_type": row.device_type,
                     "brand": row.brand, "model": row.model, "imei": row.imei,
                     "serial_number": row.serial_number} for row in page.object_list],
        "page": page.number, "has_next": page.has_next(),
    })


def _verified_token(token, organization, user):
    try:
        payload = signing.loads(token, salt=TOKEN_SALT, max_age=7200)
        if not isinstance(payload, dict) or payload.get("organization") != organization.pk or payload.get("user") != user.pk:
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, ValueError, TypeError, KeyError, AttributeError):
        raise ValidationError("Форма устарела или относится к другой мастерской. Обновите страницу.")


@never_cache
@require_POST
def intake_create(request, slug):
    _intake_access(request)
    if any(request.POST.get(key) for key in FORBIDDEN_RELATIONS) or any(
        key in request.POST for key in ("organization", "organization_id", "number", "status", "paid_amount", "final_price")
    ):
        raise PermissionDenied
    try:
        key = _verified_token(request.POST.get("token", ""), request.organization, request.user)
    except ValidationError as exc:
        return JsonResponse({"errors": {"token": exc.messages}}, status=400)

    # The organization row serializes retries even before the order counter exists.
    # The existing intake service remains the sole creator of client/device/order.
    with transaction.atomic():
        organization = Organization.objects.select_for_update().filter(
            pk=request.organization.pk, is_active=True, business_type=Organization.BusinessType.DEVICE_REPAIR,
        ).first()
        if organization is None:
            raise Http404
        previous = CRMEvent.objects.filter(
            order__organization=organization, event_type=CRMEvent.Type.CREATED, operation_key=key,
        ).select_related("order").first()
        if previous is not None:
            order = previous.order
            created = False
        else:
            with timezone.override(_zone(organization)):
                form = TenantIntakeForm(request.POST, organization=organization, include_device_map=False)
                if not form.is_valid():
                    return JsonResponse({"errors": _form_errors(form)}, status=400)
                try:
                    order = create_order_for_organization(
                        organization=organization, user=request.user,
                        member=request.tenant.member, data=form.cleaned_data,
                    )
                except ImproperlyConfigured:
                    return JsonResponse({"errors": {"unlock_code": [
                        "Код устройства сейчас не удалось защитить. Заказ не сохранён; обратитесь к администратору сервера.",
                    ]}}, status=503)
                except ValidationError as exc:
                    return JsonResponse({"errors": {"__all__": exc.messages}}, status=400)
            CRMEvent.objects.create(
                order=order, author=request.user, event_type=CRMEvent.Type.CREATED,
                description="Заказ принят через React CRM.", operation_key=key,
            )
            created = True
    order_route = {"slug": slug, "pk": order.pk}
    print_url = None
    try:
        require_document_owner(organization=organization, user=request.user, member=request.tenant.member)
    except PermissionDenied:
        pass
    else:
        print_url = reverse("tenant_crm:receipt", kwargs=order_route) + "?print=1&from=react"
    return JsonResponse({
        "id": order.pk, "number": order.number, "created": created,
        "react_url": reverse("tenant_crm:repair_react_order_detail", kwargs=order_route),
        "receipt_print_url": print_url,
    }, status=201 if created else 200)
