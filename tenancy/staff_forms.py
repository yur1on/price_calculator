from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.forms import UsernameField
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import OrganizationMember


class StaffAccountForm(forms.Form):
    name = forms.CharField(label="Имя сотрудника", max_length=120)
    username = UsernameField(label="Логин", max_length=150)
    temporary_password = forms.CharField(
        label="Временный пароль", strip=False, widget=forms.PasswordInput,
        help_text="Сотрудник обязан изменить его при первом входе.",
    )
    role = forms.ChoiceField(label="Роль", choices=(
        (OrganizationMember.Role.MASTER, "Мастер"),
        (OrganizationMember.Role.ADMIN, "Администратор"),
    ))
    percent = forms.DecimalField(
        label="Процент зарплаты мастера", min_value=0, max_value=100,
        decimal_places=2, initial=0, required=False,
    )
    pay_interval_days = forms.TypedChoiceField(
        label="Периодичность выплаты", coerce=lambda value: int(value) if value else None,
        choices=(("14", "14 дней"), ("7", "7 дней"), ("30", "30 дней"), ("", "По договорённости")),
        required=False, initial="14",
    )
    pay_schedule_start = forms.DateField(
        label="Дата начала графика", required=False, initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    is_active = forms.BooleanField(label="Доступ активен", required=False, initial=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if not isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault("class", "crm-input")

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if get_user_model().objects.filter(username__iexact=username).exists():
            raise ValidationError("Этот логин уже занят. Для существующего аккаунта используйте приглашение.")
        return username

    def clean(self):
        data = super().clean()
        if "pay_interval_days" not in self.data:
            data["pay_interval_days"] = 14
        elif data.get("pay_interval_days") == "":
            data["pay_interval_days"] = None
        if data.get("pay_interval_days") and not data.get("pay_schedule_start") and "pay_schedule_start" not in self.data:
            data["pay_schedule_start"] = timezone.localdate()
        if data.get("role") == OrganizationMember.Role.MASTER and data.get("percent") is None:
            data["percent"] = 0
        if data.get("role") == OrganizationMember.Role.MASTER and data.get("pay_interval_days") and not data.get("pay_schedule_start"):
            self.add_error("pay_schedule_start", "Укажите дату начала графика выплат.")
        password = data.get("temporary_password")
        if password:
            candidate = get_user_model()(username=data.get("username", ""), first_name=data.get("name", ""))
            try:
                password_validation.validate_password(password, candidate)
            except ValidationError as error:
                self.add_error("temporary_password", error)
        return data


class StaffEditForm(forms.Form):
    name = forms.CharField(label="Имя сотрудника", max_length=120)
    role = forms.ChoiceField(label="Роль", choices=(
        (OrganizationMember.Role.MASTER, "Мастер"),
        (OrganizationMember.Role.ADMIN, "Администратор"),
    ))
    percent = forms.DecimalField(
        label="Процент зарплаты мастера", min_value=0, max_value=100,
        decimal_places=2, required=False,
    )
    pay_interval_days = forms.TypedChoiceField(
        label="Периодичность выплаты", coerce=lambda value: int(value) if value else None,
        choices=(("14", "14 дней"), ("7", "7 дней"), ("30", "30 дней"), ("", "По договорённости")),
        required=False,
    )
    pay_schedule_start = forms.DateField(
        label="Дата начала графика", required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    is_active = forms.BooleanField(label="Доступ активен", required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if not isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault("class", "crm-input")

    def clean(self):
        data = super().clean()
        if "pay_interval_days" not in self.data:
            data.pop("pay_interval_days", None)
        elif data.get("pay_interval_days") == "":
            data["pay_interval_days"] = None
        if "pay_schedule_start" not in self.data:
            data.pop("pay_schedule_start", None)
        if data.get("role") == OrganizationMember.Role.MASTER and data.get("percent") is None:
            self.add_error("percent", "Укажите процент мастера.")
        if data.get("role") == OrganizationMember.Role.MASTER and data.get("pay_interval_days") and not data.get("pay_schedule_start"):
            self.add_error("pay_schedule_start", "Укажите дату начала графика выплат.")
        return data


class TemporaryPasswordForm(forms.Form):
    temporary_password = forms.CharField(
        label="Новый временный пароль", strip=False, widget=forms.PasswordInput,
    )

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields["temporary_password"].widget.attrs["class"] = "crm-input"

    def clean_temporary_password(self):
        value = self.cleaned_data["temporary_password"]
        password_validation.validate_password(value, self.user)
        return value
