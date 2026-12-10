"""Explicit tenant forms; never accept organization or work-unit price from POST."""

from decimal import Decimal

from django import forms

from crm.models import CRMWorkTemplate


class TenantCatalogForm(forms.Form):
    name = forms.CharField(label="Название", max_length=180, widget=forms.TextInput(attrs={"class": "crm-input"}))
    default_price = forms.DecimalField(label="Цена по умолчанию", max_digits=12, decimal_places=2, min_value=0, widget=forms.NumberInput(attrs={"class": "crm-input", "step": "0.01"}))
    description = forms.CharField(label="Описание", required=False, widget=forms.Textarea(attrs={"class": "crm-input", "rows": 3}))
    is_active = forms.BooleanField(label="Активен", required=False, initial=True)
    sort_order = forms.IntegerField(label="Порядок", min_value=0, initial=0, widget=forms.NumberInput(attrs={"class": "crm-input"}))


class TenantWorkAddForm(forms.Form):
    name = forms.CharField(label="Работа", max_length=180, required=False, widget=forms.TextInput(attrs={"class": "crm-input", "required": "required"}))
    quantity = forms.DecimalField(label="Количество", max_digits=8, decimal_places=2, min_value=Decimal("0.01"), initial=1, widget=forms.NumberInput(attrs={"class": "crm-input", "step": "0.01"}))
    unit_price = forms.DecimalField(label="Цена за единицу, BYN", max_digits=12, decimal_places=2, min_value=Decimal("0"), required=False, widget=forms.NumberInput(attrs={"class": "crm-input", "step": "0.01", "required": "required"}))
    comment = forms.CharField(label="Комментарий", max_length=255, required=False, widget=forms.TextInput(attrs={"class": "crm-input"}))
    template_id = forms.ModelChoiceField(label="Шаблон (необязательно)", required=False, queryset=CRMWorkTemplate.objects.none(), widget=forms.Select(attrs={"class": "crm-input"}))
    token = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["template_id"].queryset = CRMWorkTemplate.objects.filter(organization=organization, is_active=True).order_by("sort_order", "name")

    def clean(self):
        data = super().clean()
        template = data.get("template_id")
        data["name"] = (data.get("name") or "").strip() or (template.name if template else "")
        if not data["name"]:
            self.add_error("name", "Укажите работу.")
        if data.get("unit_price") is None and "unit_price" not in self.errors:
            if template:
                data["unit_price"] = template.default_price
            else:
                self.add_error("unit_price", "Укажите цену.")
        return data


class TenantWorkUpdateForm(forms.Form):
    name = forms.CharField(label="Работа", max_length=180)
    quantity = forms.DecimalField(label="Количество", max_digits=8, decimal_places=2, min_value=Decimal("0.01"))
    unit_price = forms.DecimalField(label="Цена за единицу, BYN", max_digits=12, decimal_places=2, min_value=Decimal("0"))
    comment = forms.CharField(label="Комментарий", max_length=255, required=False)
    token = forms.CharField(widget=forms.HiddenInput)
