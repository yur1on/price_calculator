"""Expose the public analytics counter only on explicitly approved routes."""

from django.conf import settings


PUBLIC_METRIKA_ROUTES = frozenset({
    "home",
    "privacy",
    "terms",
    "repairs:contacts",
    "repairs:brand_list",
    "repairs:model_list",
    "repairs:repair_list",
    "repairs:slot_select",
    "repairs:book",
    "repairs:booking_success",
    "news:home",
    "news:list",
    "news:category",
    "news:detail",
})


def public_metrika(request):
    route = request.resolver_match.view_name if request.resolver_match else None
    enabled = settings.YANDEX_METRIKA_ENABLED and route in PUBLIC_METRIKA_ROUTES
    return {"yandex_metrika_id": settings.YANDEX_METRIKA_ID if enabled else None}
