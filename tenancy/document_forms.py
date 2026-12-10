"""Organization-scoped document and repair-attention settings."""

from django import forms

from crm.forms import StyledFormMixin
from crm.models import CRMDocumentSettings


class TenantDocumentSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = CRMDocumentSettings
        fields = (
            "workshop_name", "address", "phone", "email", "website",
            "receipt_terms", "act_terms", "warranty_terms",
        )
        labels = {
            "address": "Адрес в документах (если отличается)",
            "phone": "Телефон в документах (если отличается)",
        }
        help_texts = {
            "address": "Оставьте пустым, чтобы использовать адрес из настроек мастерской.",
            "phone": "Оставьте пустым, чтобы использовать телефон из настроек мастерской.",
        }
        widgets = {
            "receipt_terms": forms.Textarea(attrs={"rows": 5}),
            "act_terms": forms.Textarea(attrs={"rows": 5}),
            "warranty_terms": forms.Textarea(attrs={"rows": 5}),
        }

    def __init__(self, *args, organization=None, **kwargs):
        self.organization = organization
        super().__init__(*args, **kwargs)
        self.fields["address"].required = False
        self.fields["phone"].required = False
        self.style_fields()

    def clean(self):
        data = super().clean()
        organization_address = (getattr(self.organization, "address", "") or "").strip()
        organization_phone = (getattr(self.organization, "contact_phone", "") or "").strip()
        if not (data.get("address") or "").strip() and not organization_address:
            self.add_error("address", "Укажите адрес мастерской или отдельный адрес для документов.")
        if not (data.get("phone") or "").strip() and not organization_phone:
            self.add_error("phone", "Укажите телефон мастерской или отдельный телефон для документов.")
        return data


class TenantWarningSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = CRMDocumentSettings
        fields = (
            "diagnostic_warning_hours", "approval_warning_hours",
            "waiting_part_warning_days", "ready_warning_days",
        )
        labels = {
            "diagnostic_warning_hours": "Диагностика без изменений, часов",
            "approval_warning_hours": "Согласование без изменений, часов",
            "waiting_part_warning_days": "Ожидание детали без изменений, дней",
            "ready_warning_days": "Готовый ремонт без выдачи, дней",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.update({"min": 1, "max": 3650, "inputmode": "numeric"})
        self.style_fields()

    def clean(self):
        data = super().clean()
        for name, field in self.fields.items():
            value = data.get(name)
            if value is not None and not 1 <= value <= 3650:
                self.add_error(name, f"{field.label}: укажите значение от 1 до 3650.")
        return data
