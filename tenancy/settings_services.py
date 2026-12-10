"""Organization-scoped settings writes."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404

from crm.models import CRMDocumentSettings, CRMWarrantyTerm, CRMDeviceModel

from .settings_forms import CATALOG_SETTINGS

from .document_services import require_document_owner
from .models import Organization


@transaction.atomic
def save_workshop_settings(*, organization, user, member, form):
    locked_organization = Organization.objects.select_for_update().get(pk=organization.pk)
    require_document_owner(organization=locked_organization, user=user, member=member, lock=True)
    if not form.is_valid():
        raise ValidationError("Некорректные данные мастерской.")
    previous_name = locked_organization.name
    previous_logo_name = locked_organization.logo.name if locked_organization.logo else ""
    previous_logo_storage = locked_organization.logo.storage if locked_organization.logo else None
    previous_contacts = {
        "address": locked_organization.address,
        "contact_phone": locked_organization.contact_phone,
    }
    document_settings = CRMDocumentSettings.objects.select_for_update().filter(
        organization=locked_organization,
    ).first()
    fallback_contacts = {
        "address": document_settings.address if document_settings else "",
        "contact_phone": document_settings.phone if document_settings else "",
    }
    for field in form.Meta.fields:
        value = form.cleaned_data[field]
        if field in fallback_contacts and not (value or "").strip():
            value = previous_contacts[field] or fallback_contacts[field]
        setattr(locked_organization, field, value)
    locked_organization.full_clean()
    locked_organization.save(update_fields=[*form.Meta.fields, "updated_at"])
    current_logo_name = locked_organization.logo.name if locked_organization.logo else ""
    expected_prefix = f"organization_logos/{locked_organization.public_id}/"
    if (
        previous_logo_name and previous_logo_name != current_logo_name
        and previous_logo_name.startswith(expected_prefix)
    ):
        transaction.on_commit(lambda: previous_logo_storage.delete(previous_logo_name))
    # A customized document name is intentional; only synchronize the default.
    if document_settings is not None:
        updates = {}
        if document_settings.workshop_name == previous_name:
            updates["workshop_name"] = locked_organization.name
        for organization_field, document_field in (("address", "address"), ("contact_phone", "phone")):
            old_value = previous_contacts[organization_field] or ""
            document_value = getattr(document_settings, document_field) or ""
            new_value = getattr(locked_organization, organization_field) or ""
            # A value different from an already configured organization contact is
            # an intentional document override. Empty/legacy contacts stay in sync.
            if not document_value or document_value == old_value or not old_value:
                updates[document_field] = new_value
        if updates:
            CRMDocumentSettings.objects.filter(pk=document_settings.pk).update(**updates)
    return locked_organization


@transaction.atomic
def remove_workshop_logo(*, organization, user, member):
    locked_organization = Organization.objects.select_for_update().get(pk=organization.pk)
    require_document_owner(organization=locked_organization, user=user, member=member, lock=True)
    logo = locked_organization.logo
    if not logo:
        return locked_organization
    name = logo.name
    expected_prefix = f"organization_logos/{locked_organization.public_id}/"
    if not name.startswith(expected_prefix):
        raise ValidationError("Файл логотипа не принадлежит текущей организации.")
    storage = logo.storage
    locked_organization.logo = ""
    locked_organization.save(update_fields=["logo", "updated_at"])
    transaction.on_commit(lambda: storage.delete(name))
    return locked_organization


@transaction.atomic
def save_warranty_term(*, organization, user, member, form, term_id=None):
    Organization.objects.select_for_update().get(pk=organization.pk)
    require_document_owner(organization=organization, user=user, member=member, lock=True)
    if not form.is_valid():
        raise ValidationError("Некорректный срок гарантии.")
    term = None
    if term_id:
        term = CRMWarrantyTerm.objects.select_for_update().filter(
            pk=term_id, organization=organization,
        ).first()
        if term is None:
            raise Http404
    if CRMWarrantyTerm.objects.filter(
        organization=organization, days=form.cleaned_data["days"],
    ).exclude(pk=term.pk if term else None).exists():
        raise ValidationError("Такой срок гарантии уже существует.")
    if term is None:
        term = CRMWarrantyTerm(organization=organization)
    for field in form.Meta.fields:
        setattr(term, field, form.cleaned_data[field])
    term.full_clean()
    term.save()
    return term


@transaction.atomic
def toggle_warranty_term(*, organization, user, member, term_id):
    Organization.objects.select_for_update().get(pk=organization.pk)
    require_document_owner(organization=organization, user=user, member=member, lock=True)
    term = CRMWarrantyTerm.objects.select_for_update().filter(
        pk=term_id, organization=organization,
    ).first()
    if term is None:
        raise Http404
    term.is_active = not term.is_active
    update_fields = ["is_active"]
    if not term.is_active and term.is_default:
        term.is_default = False
        update_fields.append("is_default")
    term.save(update_fields=update_fields)
    return term


@transaction.atomic
def save_catalog_setting(*, organization, user, member, kind, form, item_id=None):
    Organization.objects.select_for_update().get(pk=organization.pk)
    require_document_owner(organization=organization, user=user, member=member, lock=True)
    model = CATALOG_SETTINGS[kind][0]
    scope = {"brand__organization": organization} if model is CRMDeviceModel else {"organization": organization}
    item = None
    if item_id:
        item = model.objects.select_for_update().filter(pk=item_id, **scope).first()
        if item is None:
            raise Http404
    if not form.is_valid():
        raise ValidationError("Некорректные данные справочника.")
    if model is CRMDeviceModel:
        if form.cleaned_data["brand"].organization_id != organization.pk:
            raise ValidationError("Бренд принадлежит другой мастерской.")
        item = item or model()
    else:
        item = item or model(organization=organization)
    for field in form.Meta.fields:
        setattr(item, field, form.cleaned_data[field])
    item.full_clean()
    item.save()
    return item


@transaction.atomic
def toggle_catalog_setting(*, organization, user, member, kind, item_id):
    Organization.objects.select_for_update().get(pk=organization.pk)
    require_document_owner(organization=organization, user=user, member=member, lock=True)
    if kind not in CATALOG_SETTINGS:
        raise Http404
    model = CATALOG_SETTINGS[kind][0]
    scope = {"brand__organization": organization} if model is CRMDeviceModel else {"organization": organization}
    item = model.objects.select_for_update().filter(pk=item_id, **scope).first()
    if item is None:
        raise Http404
    item.is_active = not item.is_active
    item.save(update_fields=["is_active"])
    return item
