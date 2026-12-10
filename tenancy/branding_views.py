"""Authenticated branding; never expose the general media tree."""
from hashlib import sha256

from django.http import FileResponse, Http404
from django.urls import reverse
from django.views.decorators.http import require_GET


def workshop_logo_url(organization):
    if not organization.logo:
        return None
    version = sha256(organization.logo.name.encode()).hexdigest()[:16]
    path = reverse("tenant_crm:workshop_logo", kwargs={"slug": organization.slug})
    return f"{path}?v={version}"


@require_GET
def workshop_logo(request, slug):
    logo = request.organization.logo
    if not logo or not logo.name.startswith(f"organization_logos/{request.organization.public_id}/"):
        raise Http404
    try:
        response = FileResponse(logo.open("rb"))
    except (FileNotFoundError, OSError):
        raise Http404
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
