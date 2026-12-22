from functools import wraps
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse, Http404
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from tenancy.context import TenantContext
from tenancy.models import OrganizationMember

def repair_view(view, *, api=False):
    @never_cache
    @wraps(view)
    def scoped(request, slug, *args, **kwargs):
        if not request.user.is_authenticated:
            if api:
                return JsonResponse({"error": "Войдите в аккаунт."}, status=401)
            return login_required(view)(request, slug, *args, **kwargs)
        try:
            from tenancy.legacy_integration import ensure_legacy_member
            if slug == "tehsfera":
                ensure_legacy_member(request.user)
            member = get_object_or_404(
                OrganizationMember.objects.select_related("organization", "employee"),
                user=request.user, user__is_active=True, organization__slug=slug,
                organization__is_active=True, status=OrganizationMember.Status.APPROVED,
                must_change_password=False,
            )
            request.organization = member.organization
            request.tenant = request.tenant_context = TenantContext(member.organization, member)
            return view(request, slug, *args, **kwargs)
        except ValidationError as exc:
            if api:
                return JsonResponse({"error": exc.messages[0]}, status=409)
            raise
        except Http404:
            if api:
                return JsonResponse({"error": "Запись не найдена."}, status=404)
            raise
        except PermissionDenied:
            if api:
                return JsonResponse({"error": "Недостаточно прав для этого действия."}, status=403)
            raise
    return scoped
