"""Owner-only repair workflow editor; system state remains authoritative."""

import hashlib
import json
import re
from uuid import UUID

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.http import Http404
from django.utils import timezone

from crm.models import CRMOrder

from .models import (
    Organization, OrganizationMember, OrganizationRepairStatus,
    OrganizationRepairTransition, RepairWorkflowCreationOperation,
)


INTERMEDIATE = tuple(code for code, _ in CRMOrder.Status.choices if code not in ("ready", "issued", "canceled"))
COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


class WorkflowConflict(ValidationError):
    pass


class StatusCreateForm(forms.Form):
    name = forms.CharField(max_length=80)
    system_state = forms.ChoiceField(choices=[(code, CRMOrder.Status(code).label) for code in INTERMEDIATE])
    color = forms.RegexField(regex=COLOR_RE, max_length=7)
    display_order = forms.IntegerField(min_value=0, max_value=1000000)

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class StatusUpdateForm(forms.Form):
    name = forms.CharField(max_length=80)
    color = forms.RegexField(regex=COLOR_RE, max_length=7)
    display_order = forms.IntegerField(min_value=0, max_value=1000000)
    is_active = forms.ChoiceField(choices=(("0", "Нет"), ("1", "Да")))

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class TransitionCreateForm(forms.Form):
    from_status = forms.UUIDField()
    to_status = forms.UUIDField()


def require_workflow_editor(*, organization, user, member, lock=False):
    if organization.business_type != Organization.BusinessType.DEVICE_REPAIR or not organization.is_active:
        raise PermissionDenied
    if not user.is_authenticated or not user.is_active or member is None:
        raise PermissionDenied
    members = OrganizationMember.objects
    if lock:
        members = members.select_for_update()
    current = members.filter(
        pk=member.pk, organization=organization, user=user,
        role=OrganizationMember.Role.OWNER, status=OrganizationMember.Status.APPROVED,
        user__is_active=True,
    ).first()
    if current is None:
        raise PermissionDenied
    return current


def graph_revision(organization):
    """Use the organization row version, which changes after each editor write."""
    if connection.vendor != "postgresql":
        updated_at = Organization.objects.filter(pk=organization.pk).values_list("updated_at", flat=True).first()
        if updated_at is None:
            raise Http404
        return updated_at.isoformat()
    with connection.cursor() as cursor:
        cursor.execute("SELECT xmin::text FROM tenancy_organization WHERE id = %s", [organization.pk])
        row = cursor.fetchone()
    if row is None:
        raise Http404
    return row[0]


def _lock_org(organization):
    locked = Organization.objects.select_for_update().filter(
        pk=organization.pk, business_type=Organization.BusinessType.DEVICE_REPAIR, is_active=True,
    ).first()
    if locked is None:
        raise PermissionDenied
    return locked


def _check_revision(locked, expected_revision):
    if not expected_revision or str(expected_revision) != graph_revision(locked):
        raise WorkflowConflict("Граф статусов изменился. Обновите настройки и повторите действие.")


def _lock_graph(organization, expected_revision):
    locked = _lock_org(organization)
    _check_revision(locked, expected_revision)
    return locked


def _touch_graph(organization):
    Organization.objects.filter(pk=organization.pk).update(updated_at=timezone.now())


def _digest(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _status_values(cleaned):
    return {"name": cleaned["name"], "system_state": cleaned["system_state"],
            "color": cleaned["color"].upper(), "display_order": cleaned["display_order"]}


def _transition_values(cleaned):
    return {"from_status": str(cleaned["from_status"]), "to_status": str(cleaned["to_status"])}


@transaction.atomic
def create_status(*, organization, user, member, form, key, expected_revision):
    require_workflow_editor(organization=organization, user=user, member=member, lock=True)
    locked_org = _lock_org(organization)
    previous = RepairWorkflowCreationOperation.objects.filter(
        organization=locked_org, kind=RepairWorkflowCreationOperation.Kind.STATUS, operation_key=key,
    ).first()
    if previous is not None:
        if not form.is_valid() or previous.request_digest != _digest(_status_values(form.cleaned_data)) or previous.author_id != user.pk:
            raise WorkflowConflict("Этот ключ создания уже использован с другими данными.")
        return previous.status, False
    _check_revision(locked_org, expected_revision)
    if not form.is_valid():
        raise ValidationError(form.errors.as_json())
    values = _status_values(form.cleaned_data)
    item = OrganizationRepairStatus.objects.create(organization=locked_org, **values)
    RepairWorkflowCreationOperation.objects.create(
        organization=locked_org, kind=RepairWorkflowCreationOperation.Kind.STATUS,
        operation_key=key, author=user, request_digest=_digest(values), status=item,
    )
    _touch_graph(locked_org)
    return item, True


@transaction.atomic
def update_status(*, organization, user, member, status_id, form, expected_revision):
    require_workflow_editor(organization=organization, user=user, member=member, lock=True)
    locked_org = _lock_graph(organization, expected_revision)
    item = OrganizationRepairStatus.objects.select_for_update().filter(
        pk=status_id, organization=locked_org,
    ).first()
    if item is None:
        raise Http404
    if not form.is_valid():
        raise ValidationError(form.errors.as_json())
    values = form.cleaned_data
    active = values["is_active"] == "1"
    if item.is_system and not active:
        raise ValidationError("Системный статус нельзя отключить.")
    if not active and item.is_active and CRMOrder.objects.filter(
        organization=locked_org, workflow_status=item,
    ).exclude(status__in=(CRMOrder.Status.ISSUED, CRMOrder.Status.CANCELED)).exists():
        raise ValidationError("Статус используется активным ремонтом.")
    updates = {"name": values["name"], "color": values["color"].upper(),
               "display_order": values["display_order"], "is_active": active}
    if any(getattr(item, field) != value for field, value in updates.items()):
        OrganizationRepairStatus.objects.filter(pk=item.pk, organization=locked_org).update(
            **updates, updated_at=timezone.now(),
        )
        _touch_graph(locked_org)
        item.refresh_from_db()
    return item


def _locked_pair(organization, source_id, target_id):
    rows = list(OrganizationRepairStatus.objects.select_for_update().filter(
        organization=organization, pk__in=(source_id, target_id),
    ).order_by("pk"))
    by_id = {row.pk: row for row in rows}
    source, target = by_id.get(source_id), by_id.get(target_id)
    if source is None or target is None:
        raise Http404
    if source.pk == target.pk:
        raise ValidationError("Переход статуса в себя недоступен.")
    if not source.is_active or not target.is_active:
        raise ValidationError("Оба статуса должны быть активны.")
    if (source.system_state != target.system_state
            and target.system_state not in CRMOrder.TRANSITIONS[source.system_state]):
        raise ValidationError("Переход запрещён системным графом ремонта.")
    return source, target


@transaction.atomic
def create_transition(*, organization, user, member, form, key, expected_revision):
    require_workflow_editor(organization=organization, user=user, member=member, lock=True)
    locked_org = _lock_org(organization)
    previous = RepairWorkflowCreationOperation.objects.filter(
        organization=locked_org, kind=RepairWorkflowCreationOperation.Kind.TRANSITION, operation_key=key,
    ).first()
    if previous is not None:
        if not form.is_valid() or previous.request_digest != _digest(_transition_values(form.cleaned_data)) or previous.author_id != user.pk:
            raise WorkflowConflict("Этот ключ создания уже использован с другими данными.")
        return previous.transition, False
    _check_revision(locked_org, expected_revision)
    if not form.is_valid():
        raise ValidationError(form.errors.as_json())
    values = _transition_values(form.cleaned_data)
    source, target = _locked_pair(locked_org, form.cleaned_data["from_status"], form.cleaned_data["to_status"])
    edge, created = OrganizationRepairTransition.objects.select_for_update().get_or_create(
        organization=locked_org, from_status=source, to_status=target,
    )
    if not edge.is_active:
        OrganizationRepairTransition.objects.filter(pk=edge.pk).update(is_active=True)
        edge.is_active = True
    RepairWorkflowCreationOperation.objects.create(
        organization=locked_org, kind=RepairWorkflowCreationOperation.Kind.TRANSITION,
        operation_key=key, author=user, request_digest=_digest(values), transition=edge,
    )
    _touch_graph(locked_org)
    return edge, created


@transaction.atomic
def set_transition_active(*, organization, user, member, transition_id, active, expected_revision):
    require_workflow_editor(organization=organization, user=user, member=member, lock=True)
    locked_org = _lock_graph(organization, expected_revision)
    edge = OrganizationRepairTransition.objects.filter(
        pk=transition_id, organization=locked_org,
    ).first()
    if edge is None:
        raise Http404
    original_pair = (edge.from_status_id, edge.to_status_id)
    if active:
        _locked_pair(locked_org, edge.from_status_id, edge.to_status_id)
    edge = OrganizationRepairTransition.objects.select_for_update().get(
        pk=transition_id, organization=locked_org,
    )
    if (edge.from_status_id, edge.to_status_id) != original_pair:
        raise WorkflowConflict("Переход изменился. Обновите настройки.")
    if edge.is_active != active:
        OrganizationRepairTransition.objects.filter(pk=edge.pk).update(is_active=active)
        _touch_graph(locked_org)
        edge.is_active = active
    return edge
