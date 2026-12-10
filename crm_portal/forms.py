from django import forms
from tenancy.models import OrganizationMember
class InviteForm(forms.Form):
    email = forms.EmailField()
    role = forms.ChoiceField(choices=[
        (OrganizationMember.Role.ADMIN, "Администратор"),
        (OrganizationMember.Role.MASTER, "Мастер"),
    ])
