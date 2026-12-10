from django.contrib.auth import get_user_model
from tenancy.staff_services import invite_existing_user
INVITATION_MESSAGE = "Если аккаунт найден, приглашение доступно сотруднику в системе."
INVITATION_RATE_LIMIT = "Повторите запрос позже."
def send_staff_invitation(request, *, email, role):
    user = get_user_model().objects.filter(email__iexact=email, is_active=True).first()
    if user:
        member = invite_existing_user(organization=request.organization, actor=request.user,
                             username=user.username, role=role)
        if member:
            from django.core.mail import send_mail
            from django.conf import settings
            from django.urls import reverse
            url = request.build_absolute_uri(reverse("crm_invitations"))
            send_mail("Приглашение в CRM Техсфера",
                      "Для принятия приглашения войдите в свой аккаунт и откройте " + url,
                      settings.DEFAULT_FROM_EMAIL, [user.email])
    return True
