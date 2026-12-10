"""Missing React settings, using the existing Django forms and services."""
import hashlib
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import JsonResponse, Http404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from crm.models import CRMDocumentSettings, CRMIssueTemplate
from .branding_views import workshop_logo_url
from .models import Organization
from .repair_settings_api import _access, _errors
from .settings_forms import WorkshopSettingsForm, IssueSettingsForm
from .document_forms import TenantWarningSettingsForm
from .document_services import require_document_owner, save_document_settings
from .settings_services import save_workshop_settings, remove_workshop_logo, save_catalog_setting, toggle_catalog_setting


def _strict(request, fields, files=frozenset()):
    return (set(request.POST) == set(fields) and set(request.FILES) <= set(files)
            and all(len(request.POST.getlist(k)) == 1 for k in request.POST)
            and all(len(request.FILES.getlist(k)) == 1 for k in request.FILES))


def _invalid():
    return JsonResponse({"error": "Неизвестные или повторяющиеся поля формы."}, status=400)


def _validation(exc):
    return JsonResponse({"errors": exc.message_dict if hasattr(exc, "message_dict") else {"__all__": exc.messages}}, status=400)


def _locked(request):
    org = Organization.objects.select_for_update().get(pk=request.organization.pk)
    require_document_owner(organization=org, user=request.user, member=request.tenant.member, lock=True)
    return org


@never_cache
@require_POST
def logo(request, slug):
    _access(request)
    if not _strict(request, {"action"}, {"logo"}):
        return _invalid()
    action = request.POST["action"]
    if action not in {"upload", "remove"} or (action == "remove" and request.FILES) or (action == "upload" and "logo" not in request.FILES):
        return _invalid()
    with transaction.atomic():
        org = _locked(request)
        try:
            if action == "remove":
                saved = remove_workshop_logo(organization=org, user=request.user, member=request.tenant.member)
            else:
                data = {field: getattr(org, field) for field in WorkshopSettingsForm.Meta.fields if field != "logo"}
                form = WorkshopSettingsForm(data, request.FILES, instance=org)
                if not form.is_valid():
                    return JsonResponse({"errors": _errors(form)}, status=400)
                # A lost response followed by the same upload must not replace the file again.
                current = Organization.objects.get(pk=org.pk).logo
                upload = request.FILES["logo"]
                digest = hashlib.sha256(upload.read()).digest(); upload.seek(0)
                identical = False
                if current and current.storage.exists(current.name):
                    with current.open("rb") as old:
                        identical = hashlib.sha256(old.read()).digest() == digest
                saved = Organization.objects.get(pk=org.pk) if identical else save_workshop_settings(
                    organization=org, user=request.user, member=request.tenant.member, form=form)
        except ValidationError as exc:
            return _validation(exc)
    return JsonResponse({"logo_url": workshop_logo_url(saved)})


@never_cache
@require_http_methods(["GET", "POST"])
def warnings(request, slug):
    _access(request)
    fields = TenantWarningSettingsForm.Meta.fields
    if request.method == "GET":
        settings = CRMDocumentSettings.for_organization(request.organization) or CRMDocumentSettings()
        return JsonResponse({"values": {field: getattr(settings, field) for field in fields}})
    if not _strict(request, fields):
        return _invalid()
    with transaction.atomic():
        org = _locked(request)
        settings = CRMDocumentSettings.objects.filter(organization=org).first()
        form = TenantWarningSettingsForm(request.POST, instance=settings)
        if not form.is_valid():
            return JsonResponse({"errors": _errors(form)}, status=400)
        try:
            saved = save_document_settings(organization=org, user=request.user, member=request.tenant.member, form=form)
        except ValidationError as exc:
            return _validation(exc)
    return JsonResponse({"values": {field: getattr(saved, field) for field in fields}})


def _row(item):
    return {"id": item.pk, **{f: getattr(item, f) for f in IssueSettingsForm.Meta.fields}}


@never_cache
@require_http_methods(["GET", "POST"])
def issues(request, slug, item_id=None):
    _access(request)
    if request.method == "GET":
        rows = CRMIssueTemplate.objects.filter(organization=request.organization)
        if item_id is not None:
            rows = rows.filter(pk=item_id)
            if not rows.exists():
                raise Http404
        return JsonResponse({"issues": [_row(item) for item in rows]})
    fields = set(IssueSettingsForm.Meta.fields)
    # Checkbox may be absent in standard HTML forms.
    if (not fields - {"is_active"} <= set(request.POST) <= fields or request.FILES
            or any(len(request.POST.getlist(k)) != 1 for k in request.POST)):
        return _invalid()
    with transaction.atomic():
        org = _locked(request)
        item = None
        if item_id is not None:
            item = CRMIssueTemplate.objects.filter(organization=org, pk=item_id).first()
            if item is None:
                raise Http404
        form = IssueSettingsForm(request.POST, instance=item)
        if not form.is_valid():
            return JsonResponse({"errors": _errors(form)}, status=400)
        if item is None:
            previous = CRMIssueTemplate.objects.filter(organization=org, name=form.cleaned_data["name"]).first()
            if previous:
                # Unique tenant name plus the organization lock prevents duplicate creates.
                if all(getattr(previous, f) == form.cleaned_data[f] for f in fields):
                    return JsonResponse({"item": _row(previous), "created": False})
                return JsonResponse({"error": "Неисправность с таким названием уже существует. Откройте её для редактирования."}, status=409)
        try:
            saved = save_catalog_setting(organization=org, user=request.user, member=request.tenant.member,
                                         kind="issues", form=form, item_id=item_id)
        except ValidationError as exc:
            return _validation(exc)
    return JsonResponse({"item": _row(saved), "created": item_id is None}, status=201 if item_id is None else 200)


@never_cache
@require_POST
def issue_active(request, slug, item_id):
    _access(request)
    if not _strict(request, {"is_active"}) or request.POST["is_active"] not in {"0", "1"}:
        return _invalid()
    with transaction.atomic():
        org = _locked(request)
        item = CRMIssueTemplate.objects.filter(organization=org, pk=item_id).first()
        if item is None:
            raise Http404
        if item.is_active != (request.POST["is_active"] == "1"):
            item = toggle_catalog_setting(organization=org, user=request.user, member=request.tenant.member, kind="issues", item_id=item_id)
    return JsonResponse({"item": _row(item)})
