from django.http import Http404
from django.shortcuts import redirect
from django.urls import path, reverse
from django.urls.resolvers import URLPattern
from django.views.decorators.http import require_safe

from tenancy import repair_react_views as views

from .access import repair_view
from .react_operation_urls import urlpatterns as operation_urls
from .react_order_urls import urlpatterns as order_urls
from .react_settings_urls import urlpatterns as settings_urls


app_name = "tenant_crm"


@require_safe
def bookmark(request, slug, screen=None, kind=None, **params):
    if kind is not None:
        if kind not in {"receipt", "act", "warranty"}:
            raise Http404
        screen = kind
    return redirect(reverse(f"tenant_crm:{screen}", kwargs={"slug": slug, **params}, query=request.GET))


screens = [
    path("repair/react/appointments/", views.shell, name="repair_react_appointments"),
    path("repair/react/capacity/", views.shell, name="repair_react_capacity"),
    path("", views.shell, name="repair_react_shell"),
    path("repair/react/", views.shell, name="repair_react_entry"),
    path("repair/react/orders/", views.shell, name="repair_react_orders"),
    path("repair/react/orders/new/", views.shell, name="repair_react_order_new"),
    path("repair/react/orders/<int:pk>/", views.shell, name="repair_react_order_detail"),
    path("repair/react/clients/", views.shell, name="repair_react_clients"),
    path("repair/react/clients/<int:client_pk>/", views.shell, name="repair_react_client_detail"),
    path("repair/react/services/", views.shell, name="repair_react_services"),
    path("repair/react/stock/", views.shell, name="repair_react_stock"),
    path("repair/react/analytics/", views.shell, name="repair_react_analytics"),
    path("repair/react/finance/", views.shell, name="repair_react_finance"),
    path("repair/react/payroll/", views.shell, name="repair_react_payroll"),
    path("repair/react/my-salary/", views.shell, name="repair_react_my_salary"),
    path("repair/react/employees/", views.shell, name="repair_react_employees"),
    path("repair/react/settings/", views.shell, name="repair_react_settings"),
    path("repair/react/payroll/distributions/", views.shell, name="repair_react_distributions"),
    path("repair/react/suppliers/", views.shell, name="repair_react_suppliers"),
    path("repair/react/suppliers/<int:supplier_pk>/", views.shell, name="repair_react_supplier_detail"),
]

bookmarks = [
    path("orders/", bookmark, {"screen": "repair_react_orders"}, name="order_list"),
    path("orders/new/", bookmark, {"screen": "repair_react_order_new"}, name="order_create"),
    path("orders/<int:pk>/", bookmark, {"screen": "repair_react_order_detail"}, name="order_detail"),
    path("orders/<int:pk>/documents/<slug:kind>/", bookmark),
    path("clients/", bookmark, {"screen": "repair_react_clients"}),
    path("clients/<int:client_pk>/", bookmark, {"screen": "repair_react_client_detail"}),
    path("services/", bookmark, {"screen": "repair_react_services"}),
    path("stock/", bookmark, {"screen": "repair_react_stock"}),
    path("suppliers/", bookmark, {"screen": "repair_react_suppliers"}),
    path("finance/", bookmark, {"screen": "repair_react_finance"}),
    path("payroll/", bookmark, {"screen": "repair_react_payroll"}),
    path("team/", bookmark, {"screen": "repair_react_employees"}),
    path("settings/", bookmark, {"screen": "repair_react_settings"}),
]

shared_api = [
    path("repair/api/context/", views.context, name="repair_react_context"),
    path("repair/api/dashboard/", views.dashboard, name="repair_react_dashboard"),
    path("repair/api/orders/", views.orders, name="repair_react_orders_api"),
    path("repair/api/clients/", views.clients, name="repair_react_clients_api"),
    path("repair/api/clients/<int:client_pk>/", views.client_detail, name="repair_react_client_detail_api"),
    path("repair/api/orders/<int:pk>/", views.order_detail, name="repair_react_order_detail_api"),
    path("repair/api/orders/<int:pk>/works/", views.order_work_add, name="repair_react_work_add_api"),
    path("repair/api/orders/<int:pk>/work-log/", views.order_work_log, name="repair_react_work_log_api"),
    path("repair/api/orders/<int:pk>/works/<int:work_pk>/update/", views.order_work_update, name="repair_react_work_update_api"),
    path("repair/api/orders/<int:pk>/works/<int:work_pk>/delete/", views.order_work_delete, name="repair_react_work_delete_api"),
    path("repair/api/orders/<int:pk>/status/", views.order_status, name="repair_react_order_status_api"),
    path("repair/api/orders/<int:pk>/assign/", views.order_assign, name="repair_react_order_assign_api"),
]

urlpatterns = [
    URLPattern(
        entry.pattern,
        repair_view(entry.callback, api=str(entry.pattern).startswith("repair/api/")),
        entry.default_args,
        entry.name,
    )
    for entry in screens + shared_api + order_urls + operation_urls + settings_urls + bookmarks
]
