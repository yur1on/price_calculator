"""Tenant-scoped repair status catalog and owner-only workflow editor."""

from uuid import UUID, uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .models import Organization
from .repair_react_views import _repair_context
from .repair_status_services import repair_status_schema_ready, status_catalog
from .repair_status_editor_services import (
    StatusCreateForm, StatusUpdateForm, TransitionCreateForm, WorkflowConflict,
    create_status, create_transition, graph_revision, require_workflow_editor,
    set_transition_active, update_status,
)


TOKEN_SALT = "repair-workflow-create-v1"
KINDS = {"status", "transition"}


def workflow_editor_schema_ready():
    return "tenancy_repairworkflowcreationoperation" in connection.introspection.table_names()


def _ready():
    if not repair_status_schema_ready() or not workflow_editor_schema_ready():
        return JsonResponse({"error": "Редактор статусов пока недоступен: ожидается миграция схемы."}, status=503)
    return None


def _owner(request):
    _repair_context(request)
    require_workflow_editor(
        organization=request.organization, user=request.user, member=request.tenant.member,
    )


def _strict(request, fields):
    return not request.FILES and set(request.POST) == fields and all(
        len(request.POST.getlist(name)) == 1 for name in request.POST
    )


def _key(token, request, kind):
    try:
        payload = signing.loads(token, salt=TOKEN_SALT, max_age=7200)
        if (payload["organization"] != request.organization.pk
                or payload["user"] != request.user.pk or payload["kind"] != kind):
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
        raise ValidationError("Ключ операции недействителен. Откройте новую форму.")


def _form_errors(form):
    return {name: [str(message) for message in messages] for name, messages in form.errors.items()}


def _error(exc, form=None):
    if isinstance(exc, WorkflowConflict):
        return JsonResponse({"error": exc.messages[0]}, status=409)
    if form is not None and form.errors:
        return JsonResponse({"errors": _form_errors(form)}, status=400)
    return JsonResponse({"error": exc.messages[0]}, status=400)


def _status_row(item):
    return {"id": str(item.pk), "name": item.name, "system_state": item.system_state,
            "color": item.color, "display_order": item.display_order,
            "is_active": item.is_active, "is_system": item.is_system}


def _transition_row(edge):
    return {"id": edge.pk, "from_id": str(edge.from_status_id),
            "to_id": str(edge.to_status_id), "is_active": edge.is_active}


@never_cache
@require_GET
def listing(request, slug):
    _repair_context(request)
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    statuses, transitions = status_catalog(request.organization)
    return JsonResponse({
        "statuses": statuses,
        "transitions": transitions,
        "schema_ready": repair_status_schema_ready(),
        "editor_schema_ready": workflow_editor_schema_ready(),
        "editable": request.tenant.member.role == "owner" and workflow_editor_schema_ready(),
        "graph_revision": graph_revision(request.organization),
    })


@never_cache
@require_GET
def creation_token(request, slug, kind):
    _owner(request)
    unavailable = _ready()
    if unavailable:
        return unavailable
    if kind not in KINDS:
        return JsonResponse({"error": "Неизвестный тип операции."}, status=404)
    return JsonResponse({"token": signing.dumps({
        "organization": request.organization.pk, "user": request.user.pk,
        "kind": kind, "key": str(uuid4()),
    }, salt=TOKEN_SALT)})


@never_cache
@require_POST
def create_status_view(request, slug):
    _owner(request)
    unavailable = _ready()
    if unavailable:
        return unavailable
    if not _strict(request, {"name", "system_state", "color", "display_order", "token", "graph_revision"}):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    form = StatusCreateForm(request.POST)
    try:
        key = _key(request.POST["token"], request, "status")
        item, created = create_status(
            organization=request.organization, user=request.user, member=request.tenant.member,
            form=form, key=key, expected_revision=request.POST["graph_revision"],
        )
    except (ValidationError, IntegrityError) as exc:
        return _error(exc, form) if isinstance(exc, ValidationError) else JsonResponse({"error": "Статус с таким названием уже существует."}, status=409)
    return JsonResponse({"item": _status_row(item), "created": created,
                         "graph_revision": graph_revision(request.organization)}, status=201 if created else 200)


@never_cache
@require_POST
def update_status_view(request, slug, status_id):
    _owner(request)
    unavailable = _ready()
    if unavailable:
        return unavailable
    if not _strict(request, {"name", "color", "display_order", "is_active", "graph_revision"}):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    form = StatusUpdateForm(request.POST)
    try:
        item = update_status(
            organization=request.organization, user=request.user, member=request.tenant.member,
            status_id=status_id, form=form, expected_revision=request.POST["graph_revision"],
        )
    except (ValidationError, IntegrityError) as exc:
        return _error(exc, form) if isinstance(exc, ValidationError) else JsonResponse({"error": "Статус с таким названием уже существует."}, status=409)
    return JsonResponse({"item": _status_row(item), "graph_revision": graph_revision(request.organization)})


@never_cache
@require_POST
def create_transition_view(request, slug):
    _owner(request)
    unavailable = _ready()
    if unavailable:
        return unavailable
    if not _strict(request, {"from_status", "to_status", "token", "graph_revision"}):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    form = TransitionCreateForm(request.POST)
    try:
        key = _key(request.POST["token"], request, "transition")
        edge, created = create_transition(
            organization=request.organization, user=request.user, member=request.tenant.member,
            form=form, key=key, expected_revision=request.POST["graph_revision"],
        )
    except (ValidationError, IntegrityError) as exc:
        return _error(exc, form) if isinstance(exc, ValidationError) else JsonResponse({"error": "Переход уже существует."}, status=409)
    return JsonResponse({"item": _transition_row(edge), "created": created,
                         "graph_revision": graph_revision(request.organization)}, status=201 if created else 200)


@never_cache
@require_POST
def set_transition_active_view(request, slug, transition_id):
    _owner(request)
    unavailable = _ready()
    if unavailable:
        return unavailable
    if not _strict(request, {"is_active", "graph_revision"}) or request.POST["is_active"] not in ("0", "1"):
        return JsonResponse({"error": "Укажите требуемое состояние перехода."}, status=400)
    try:
        edge = set_transition_active(
            organization=request.organization, user=request.user, member=request.tenant.member,
            transition_id=transition_id, active=request.POST["is_active"] == "1",
            expected_revision=request.POST["graph_revision"],
        )
    except ValidationError as exc:
        return _error(exc)
    return JsonResponse({"item": _transition_row(edge), "graph_revision": graph_revision(request.organization)})
