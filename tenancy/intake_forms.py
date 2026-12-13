"""The safe subset of the original intake form for tenant-owned repairs."""

from django import forms
from django.utils import timezone

from crm.forms import StyledFormMixin
from crm.models import (
    CRMBrand, CRMClient, CRMDevice, CRMDeviceModel, CRMDeviceType,
    CRMIssueTemplate, CRMOrder, CRMWarrantyTerm,
)
from .models import Organization, OrganizationMember


class TenantIntakeForm(StyledFormMixin, forms.Form):
    existing_client = forms.ModelChoiceField(CRMClient.objects.none(), label="Существующий клиент", required=False)
    client_name = forms.CharField(label="Имя клиента", max_length=160, required=False)
    phone = forms.CharField(label="Телефон", max_length=40, required=False)
    additional_phone = forms.CharField(label="Дополнительный телефон", max_length=40, required=False)
    email = forms.EmailField(label="Email", required=False)
    city = forms.CharField(label="Город", max_length=120, required=False)
    client_note = forms.CharField(label="Заметка о клиенте", required=False, widget=forms.Textarea(attrs={"rows": 2}))
    source = forms.CharField(label="Откуда узнал", max_length=120, required=False)
    existing_device = forms.ModelChoiceField(CRMDevice.objects.none(), label="Существующее устройство", required=False)
    device_type = forms.CharField(label="Тип устройства", max_length=80, required=False,
                                  widget=forms.TextInput(attrs={"list": "tenant-device-types"}))
    brand = forms.CharField(label="Бренд", max_length=100, required=False,
                            widget=forms.TextInput(attrs={"list": "tenant-brands"}))
    device_model = forms.CharField(label="Модель", max_length=140, required=False,
                                   widget=forms.TextInput(attrs={"list": "tenant-device-models"}))
    imei = forms.CharField(label="IMEI", max_length=32, required=False)
    serial_number = forms.CharField(label="Серийный номер", max_length=120, required=False)
    color = forms.CharField(label="Цвет", max_length=80, required=False)
    condition = forms.CharField(label="Состояние при приёме", required=False, widget=forms.Textarea(attrs={"rows": 2}))
    included_items = forms.CharField(label="Комплектность", required=False, widget=forms.Textarea(attrs={"rows": 2}))
    unlock_code = forms.CharField(label="Код устройства", max_length=255, required=False,
                                  widget=forms.PasswordInput(render_value=True, attrs={"autocomplete": "off"}))
    issue_hint = forms.ModelChoiceField(CRMIssueTemplate.objects.none(), label="Шаблон неисправности", required=False)
    issue_description = forms.CharField(label="Причина обращения", required=False,
                                        widget=forms.Textarea(attrs={"rows": 3}))
    warranty_days = forms.IntegerField(label="Гарантия, дней", min_value=0, required=False,
                                       widget=forms.NumberInput(attrs={"list": "tenant-warranty-terms"}))
    assignee = forms.ModelChoiceField(OrganizationMember.objects.none(), label="Мастер при приёмке", required=False)
    order_type = forms.ChoiceField(label="Тип заказа", choices=CRMOrder.Type.choices, initial=CRMOrder.Type.PAID, required=False)
    agreed_price = forms.DecimalField(label="Стоимость при оформлении, BYN", min_value=0,
                                       max_digits=12, decimal_places=2, required=False)
    estimated_work_minutes_snapshot = forms.IntegerField(label="Плановое время, минут", min_value=1, initial=60, required=False)
    accepted_at = forms.SplitDateTimeField(label="Дата и время приёмки", initial=timezone.localtime,
                                            required=False,
                                            widget=forms.SplitDateTimeWidget(date_attrs={"type": "date"},
                                                                             time_attrs={"type": "time"}))
    internal_note = forms.CharField(label="Внутренняя заметка", required=False, widget=forms.Textarea(attrs={"rows": 3}))
    device_note = forms.CharField(label="Заметка об устройстве", required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, organization, include_device_map=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["existing_client"].queryset = CRMClient.objects.filter(organization=organization).order_by("name", "pk")
        self.fields["existing_device"].queryset = CRMDevice.objects.filter(
            client__organization=organization,
        ).select_related("client").order_by("client__name", "pk")
        self.fields["existing_device"].label_from_instance = lambda device: f"{device.client.name} · {device.display_name}"
        self.device_client_map = {
            str(device.pk): device.client_id for device in self.fields["existing_device"].queryset
        } if include_device_map else {}
        self.fields["assignee"].queryset = OrganizationMember.objects.filter(
            organization=organization, status=OrganizationMember.Status.APPROVED,
            role__in=(OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER), user__is_active=True,
        ).order_by("role", "user__username")
        self.fields["assignee"].label_from_instance = lambda member: (
            member.employee.name if member.employee_id else member.user.get_username()
        )
        self.device_types = list(CRMDeviceType.objects.filter(organization=organization, is_active=True))
        self.brands = list(CRMBrand.objects.filter(organization=organization, is_active=True))
        self.device_models = list(CRMDeviceModel.objects.filter(
            brand__organization=organization, brand__is_active=True, is_active=True,
        ).select_related("brand"))
        self.fields["issue_hint"].queryset = CRMIssueTemplate.objects.filter(
            organization=organization, is_active=True,
        )
        terms = CRMWarrantyTerm.objects.filter(organization=organization, is_active=True)
        self.warranty_terms = list(terms)
        default = next((term.days for term in self.warranty_terms if term.is_default), None)
        self.fields["warranty_days"].initial = default
        self.style_fields()

    def clean(self):
        data = super().clean()
        client = data.get("existing_client")
        device = data.get("existing_device")
        if not client and not (data.get("client_name") and data.get("phone")):
            self.add_error("phone", "Выберите клиента или заполните имя и телефон.")
        if device and (not client or device.client_id != client.pk):
            self.add_error("existing_device", "Устройство должно принадлежать выбранному клиенту.")
        if not device and not data.get("device_type"):
            self.add_error("device_type", "Выберите устройство или укажите его тип.")
        if not data.get("issue_description") and data.get("issue_hint"):
            data["issue_description"] = data["issue_hint"].text
        if not data.get("issue_description"):
            self.add_error("issue_description", "Укажите причину обращения или выберите шаблон.")
        if data.get("order_type") == CRMOrder.Type.WARRANTY and data.get("agreed_price"):
            self.add_error("agreed_price", "Для гарантийного ремонта укажите 0 BYN.")
        data["estimated_work_minutes_snapshot"] = data.get("estimated_work_minutes_snapshot") or 60
        return data


class TenantOrderEditForm(StyledFormMixin, forms.ModelForm):
    """Non-financial repair details; price and assignee keep audited workflows."""

    class Meta:
        model = CRMOrder
        fields = [
            "issue_description", "diagnostic_result", "internal_note",
            "warranty_days", "estimated_work_minutes_snapshot",
        ]
        widgets = {
            "issue_description": forms.Textarea(attrs={"rows": 3}),
            "diagnostic_result": forms.Textarea(attrs={"rows": 4}),
            "internal_note": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["estimated_work_minutes_snapshot"].required = True
        self.style_fields()


class IssuedOwnerEditForm(TenantOrderEditForm):
    correction_price = forms.DecimalField(label="Новая стоимость, BYN", min_value=0, max_digits=12, decimal_places=2)
    correction_reason = forms.CharField(label="Причина изменения стоимости", required=False, max_length=2000)
    expected_price = forms.DecimalField(widget=forms.HiddenInput, max_digits=12, decimal_places=2)
    operation_key = forms.UUIDField(widget=forms.HiddenInput)
