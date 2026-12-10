"""Forms for the tenant UI; organization ownership is also checked in services."""

from django import forms
from django.utils import timezone

from finance.models import Supplier, SupplierPayment


class TenantSupplierForm(forms.ModelForm):
    class Meta:
        model = Supplier
        fields = ("name", "contact_person", "phone", "messenger", "comment", "is_active")
        widgets = {"comment": forms.Textarea(attrs={"rows": 3})}


class TenantReceiptForm(forms.Form):
    supplier = forms.ModelChoiceField(label="Поставщик", queryset=Supplier.objects.none())
    part_name = forms.CharField(label="Наименование запчасти", max_length=160)
    quantity = forms.IntegerField(label="Количество", min_value=1, max_value=1000)
    unit_cost = forms.DecimalField(label="Закупочная цена за единицу", min_value=0.01, max_digits=12, decimal_places=2)
    date = forms.DateField(label="Дата поступления", widget=forms.DateInput(attrs={"type": "date"}))
    order_number = forms.CharField(label="Номер накладной", max_length=120, required=False)
    warranty_days = forms.IntegerField(label="Гарантия поставщика, дней", min_value=0, required=False, initial=0)
    comment = forms.CharField(label="Примечание", required=False, widget=forms.Textarea(attrs={"rows": 3}))
    operation_key = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["supplier"].queryset = Supplier.objects.filter(
            organization=organization, is_active=True,
        ).order_by("name")
        if not self.is_bound:
            self.fields["date"].initial = timezone.localdate()

    def clean_warranty_days(self):
        days = self.cleaned_data["warranty_days"]
        return 0 if days is None else days


class TenantReceiptMetadataForm(forms.Form):
    """Only fields that do not change stock instances or purchasing amounts."""

    warranty_days = forms.IntegerField(min_value=0, required=False)
    order_number = forms.CharField(max_length=120, required=False)
    comment = forms.CharField(required=False)

    def clean_warranty_days(self):
        return self.cleaned_data["warranty_days"] or 0


class TenantSupplierPaymentForm(forms.ModelForm):
    class Meta:
        model = SupplierPayment
        fields = ("date", "amount", "payment_method", "comment")
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}),
            "comment": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            self.fields["date"].initial = timezone.localdate()


def style(form):
    for field in form.fields.values():
        if not isinstance(field.widget, forms.HiddenInput):
            field.widget.attrs.setdefault("class", "finance-input")
    return form
