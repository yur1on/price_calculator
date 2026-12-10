from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.views.decorators.http import require_safe

@login_required
@require_safe
def entry(request):
    from django.conf import settings
    if not settings.CRM_REACT_ENABLED:
        from crm.views import dashboard
        return dashboard(request)
    return redirect("tenant_crm:repair_react_orders",slug="tehsfera")


@login_required
def invitations(request):
    from django.core.exceptions import ValidationError
    from django.shortcuts import render
    from django.views.decorators.csrf import csrf_protect
    from tenancy.models import OrganizationMember
    from tenancy.staff_services import accept_invitation
    if request.method == "POST":
        member = accept_invitation(user=request.user, member_id=request.POST.get("membership"))
        return redirect("tenant_crm:repair_react_orders", slug=member.organization.slug)
    if request.method != "GET":
        from django.http import HttpResponseNotAllowed
        return HttpResponseNotAllowed(["GET","POST"])
    return render(request,"crm_portal/invitations.html",{
        "invitations":OrganizationMember.objects.filter(user=request.user,status="invited").select_related("organization"),
    })
