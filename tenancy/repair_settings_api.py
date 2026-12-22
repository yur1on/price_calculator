"""Basic DEVICE_REPAIR settings through the existing workshop form and service."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from crm.models import CRMDocumentSettings

from .document_services import require_document_owner
from .branding_views import workshop_logo_url
from .models import Organization, RepairWorkPolicy
from .settings_forms import WorkshopSettingsForm
from .settings_services import save_workshop_settings
from .work_policy_services import policy_table_available, repair_tasks_enabled, new_repair_schema_available, new_repair_enabled


BASIC_FIELDS = {"name", "city", "contact_phone", "address"}
EDITABLE_FIELDS = BASIC_FIELDS | {"time_zone"}


def _access(request):
    if (request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR
            or request.tenant.member is None or not request.user.is_authenticated):
        raise PermissionDenied
    require_document_owner(
        organization=request.organization, user=request.user, member=request.tenant.member,
    )


def _values(organization):
    return {
        "name": organization.name,
        "city": organization.city,
        "contact_phone": organization.contact_phone,
        "address": organization.address,
        "time_zone": organization.time_zone,
        "currency": "BYN",
        "logo_url": workshop_logo_url(organization),
        "repair_tasks_enabled": repair_tasks_enabled(organization),
        "repair_tasks_available": policy_table_available(),
        "new_repair_available": new_repair_schema_available(),
        "new_repair_enabled": new_repair_enabled(organization),
    }


def _errors(form):
    return {field: [str(message) for message in messages] for field, messages in form.errors.items()}


@never_cache
@require_GET
def detail(request, slug):
    _access(request)
    return JsonResponse({"settings": _values(request.organization),
                         "editable_fields": sorted(EDITABLE_FIELDS)})


@never_cache
@require_POST
def update(request, slug):
    _access(request)
    if (not BASIC_FIELDS <= set(request.POST) <= EDITABLE_FIELDS
            or any(len(request.POST.getlist(field)) != 1 for field in request.POST)
            or request.FILES):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    with transaction.atomic():
        organization = Organization.objects.select_for_update().get(pk=request.organization.pk)
        # Older React clients omit time_zone; preserve it in that case.
        data = request.POST.copy()
        data.setdefault("time_zone", organization.time_zone)
        configuration = CRMDocumentSettings.for_organization(organization)
        initial = {}
        if configuration is not None:
            if not organization.address:
                initial["address"] = configuration.address
            if not organization.contact_phone:
                initial["contact_phone"] = configuration.phone
        form = WorkshopSettingsForm(data, instance=organization, initial=initial)
        if not form.is_valid():
            return JsonResponse({"errors": _errors(form)}, status=400)
        try:
            saved = save_workshop_settings(
                organization=organization, user=request.user,
                member=request.tenant.member, form=form,
            )
        except ValidationError as exc:
            errors = exc.message_dict if hasattr(exc, "message_dict") else {"__all__": exc.messages}
            return JsonResponse({"errors": errors}, status=400)
    return JsonResponse({"settings": _values(saved)})


@never_cache
@require_POST
def work_policy(request, slug):
    _access(request)
    if not policy_table_available():
        return JsonResponse({"error": "Миграция нового режима работ ещё не применена."}, status=503)
    if request.FILES or set(request.POST) != {"enabled"} or len(request.POST.getlist("enabled")) != 1:
        return JsonResponse({"error": "Укажите один допустимый режим работ."}, status=400)
    raw = request.POST["enabled"]
    if raw not in ("0", "1"):
        return JsonResponse({"error": "Некорректный режим работ."}, status=400)
    with transaction.atomic():
        organization = Organization.objects.select_for_update().get(
            pk=request.organization.pk, business_type=Organization.BusinessType.DEVICE_REPAIR,
        )
        require_document_owner(
            organization=organization, user=request.user, member=request.tenant.member, lock=True,
        )
        enabled = raw == "1"
        policy = RepairWorkPolicy.objects.select_for_update().filter(organization=organization).first()
        changed = (policy.enabled if policy else False) != enabled
        if changed:
            if policy is None:
                RepairWorkPolicy.objects.create(organization=organization, enabled=True)
            else:
                policy.enabled = enabled
                policy.save(update_fields=["enabled"])
    return JsonResponse({"repair_tasks_enabled": enabled, "changed": changed})


@never_cache
@require_POST
def repair_system(request, slug):
    _access(request)
    if not new_repair_schema_available():
        return JsonResponse({"error": "Миграции системы ремонта ещё не применены."}, status=503)
    if request.FILES or set(request.POST) != {"enabled"} or len(request.POST.getlist("enabled")) != 1 or request.POST["enabled"] not in ("0", "1"):
        return JsonResponse({"error": "Некорректное значение режима."}, status=400)
    from .models import RepairSystemPolicy
    with transaction.atomic():
        organization = Organization.objects.select_for_update().get(pk=request.organization.pk, business_type=Organization.BusinessType.DEVICE_REPAIR)
        require_document_owner(organization=organization, user=request.user, member=request.tenant.member, lock=True)
        policy = RepairSystemPolicy.objects.select_for_update().filter(organization=organization).first()
        enabled = request.POST["enabled"] == "1"
        changed = (policy.enabled if policy else False) != enabled
        if changed:
            if policy is None:
                RepairSystemPolicy.objects.create(organization=organization, enabled=enabled)
            else:
                policy.enabled = enabled
                policy.save(update_fields=["enabled"])
    return JsonResponse({"new_repair_enabled": enabled, "changed": changed})


from django.views.decorators.http import require_http_methods

@never_cache
@require_http_methods(["GET", "POST"])
def online_booking(request, slug):
    _access(request)
    if request.organization.slug != "tehsfera":
        raise PermissionDenied
    from repairs.models import OnlineBookingSettings
    from django.conf import settings
    if request.method == "POST":
        from django import forms
        class PolicyForm(forms.Form):
            repairs_max_parallel_appointments = forms.IntegerField(min_value=1, max_value=100)
            include_internal = forms.BooleanField(required=False)
        if set(request.POST) - {"repairs_max_parallel_appointments", "include_internal"} or any(len(request.POST.getlist(k)) != 1 for k in request.POST):
            return JsonResponse({"error":"Некорректная форма."},status=400)
        form = PolicyForm(request.POST)
        if not form.is_valid():
            return JsonResponse({"errors":_errors(form)},status=400)
        with transaction.atomic():
            Organization.objects.select_for_update().get(pk=request.organization.pk)
            row,_ = OnlineBookingSettings.objects.select_for_update().get_or_create(pk=1)
            row.repairs_max_parallel_appointments = form.cleaned_data["repairs_max_parallel_appointments"]
            row.include_internal = form.cleaned_data["include_internal"]
            row.save()
    row = OnlineBookingSettings.objects.filter(pk=1).first()
    return JsonResponse({"repairs_max_parallel_appointments":row.repairs_max_parallel_appointments if row and row.repairs_max_parallel_appointments is not None else settings.REPAIRS_MAX_PARALLEL_APPOINTMENTS,
        "include_internal":bool(row and row.include_internal)})
