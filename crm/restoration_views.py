from functools import wraps
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, render
from accounts.access import is_tehsfera_admin
from crm.permissions import crm_permission_required
from crm.selectors import orders_for_user
from finance.models import OrderAnnulment


def preserve_extended_record(view):
    @wraps(view)
    @crm_permission_required()
    def checked(request, pk, *args, **kwargs):
        order = get_object_or_404(orders_for_user(request.user), pk=pk)
        if order.is_quick or OrderAnnulment.objects.filter(order_id=pk).exists():
            if request.method not in {"GET", "HEAD"}:
                raise PermissionDenied("Эта сохранённая запись доступна только для просмотра.")
            return render(request, "crm/preserved_order.html", {
                "order":order,
                "corrections":order.price_corrections.order_by("created_at") if is_tehsfera_admin(request.user) else (),
                "show_finance":is_tehsfera_admin(request.user),
            })
        return view(request, pk, *args, **kwargs)
    return checked
