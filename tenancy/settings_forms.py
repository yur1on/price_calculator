"""Forms for organization-owned settings, never global Django configuration."""

from django import forms
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from crm.forms import StyledFormMixin
from crm.models import CRMBrand, CRMDeviceModel, CRMDeviceType, CRMIssueTemplate, CRMWarrantyTerm

from .models import Organization


class WorkshopSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Organization
        fields = ("name", "logo", "city", "time_zone", "contact_phone", "address")
        labels = {
            "name": "Название мастерской", "city": "Город", "time_zone": "Часовой пояс",
            "contact_phone": "Телефон", "address": "Адрес",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["city"].help_text = (
            "Город хранится в профиле организации. В документах используется полный адрес."
        )
        self.fields["time_zone"].help_text = "Например, Europe/Minsk. Нужен для счётчика «Выданы сегодня»."
        self.fields["time_zone"].required = False
        self.style_fields()

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if not name:
            raise forms.ValidationError("Укажите название мастерской.")
        return name

    def clean_time_zone(self):
        value = (self.cleaned_data.get("time_zone") or getattr(self.instance, "time_zone", "Europe/Minsk")).strip()
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise forms.ValidationError("Укажите корректный часовой пояс, например Europe/Minsk.")
        return value

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        if hasattr(logo, "content_type") and logo.size > 2 * 1024 * 1024:
            raise forms.ValidationError("Размер логотипа не должен превышать 2 МБ.")
        return logo


class TenantWarrantyTermForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = CRMWarrantyTerm
        fields = ("days", "label", "sort_order", "is_default", "is_active")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["sort_order"].required = False
        self.fields["sort_order"].initial = getattr(self.instance, "sort_order", 0) or 0
        self.style_fields()

    def clean_sort_order(self):
        value = self.cleaned_data.get("sort_order")
        return value if value is not None else (getattr(self.instance, "sort_order", 0) or 0)


class DeviceTypeSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = CRMDeviceType
        fields = ("name", "is_active", "sort_order")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style_fields()


class BrandSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = CRMBrand
        fields = ("name", "is_active", "sort_order")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style_fields()


class DeviceModelSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = CRMDeviceModel
        fields = ("brand", "name", "is_active", "sort_order")

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["brand"].queryset = CRMBrand.objects.filter(
            organization=organization, is_active=True,
        ).order_by("name")
        self.style_fields()


class IssueSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = CRMIssueTemplate
        fields = ("name", "text", "is_active", "sort_order")
        widgets = {"text": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style_fields()


CATALOG_SETTINGS = {
    "device-types": (CRMDeviceType, DeviceTypeSettingsForm, "Типы устройств"),
    "brands": (CRMBrand, BrandSettingsForm, "Бренды"),
    "models": (CRMDeviceModel, DeviceModelSettingsForm, "Модели"),
    "issues": (CRMIssueTemplate, IssueSettingsForm, "Неисправности"),
}
