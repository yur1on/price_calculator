"""Original repair APIs and Django print/edit views mounted by the tenant router."""

from django.urls import path
from tenancy import attachment_views
from tenancy.annulment_views import annul

from tenancy import (
    experimental_repair_api,
    repair_client_api,
    repair_customer_finance_api,
    repair_document_views,
    repair_intake_api,
    repair_issue_api,
    repair_part_api,
    repair_service_api,
    repair_task_api,
    repair_work_agreement_api,
)


urlpatterns = [
    path("orders/<int:pk>/annul/", annul, name="order_annul"),
    path("repair/api/orders/<int:pk>/attachments/", attachment_views.attachments, name="attachments"),
    path("repair/api/orders/<int:pk>/attachments/<int:attachment_pk>/", attachment_views.download, name="attachment_download"),
    path("repair/react/experimental/new/", experimental_repair_api.new_screen, name="experimental_repair_new"),
    path("repair/api/experimental/orders/", experimental_repair_api.create_order, name="experimental_repair_create"),
    path("repair/react/experimental/orders/<int:pk>/", experimental_repair_api.screen, name="experimental_repair_screen"),
    path("repair/api/experimental/orders/<int:pk>/initialize/", experimental_repair_api.initialize, name="experimental_repair_initialize"),
    path("repair/api/experimental/orders/<int:pk>/works/", experimental_repair_api.works, name="experimental_repair_works"),
    path("repair/api/experimental/orders/<int:pk>/finish/", experimental_repair_api.finish, name="experimental_repair_finish"),
    path("repair/api/experimental/orders/<int:pk>/advance/", experimental_repair_api.advance, name="experimental_repair_advance"),
    path("repair/api/experimental/orders/<int:pk>/works/<int:work_pk>/", experimental_repair_api.change, name="experimental_repair_change"),
    path("repair/api/clients/create-token/", repair_client_api.creation_token, name="repair_react_client_create_token"),
    path("repair/api/services/", repair_service_api.services, name="repair_react_services_api"),
    path("repair/api/services/create-token/", repair_service_api.creation_token, name="repair_react_service_create_token"),
    path("repair/api/services/<int:service_pk>/", repair_service_api.update_service, name="repair_react_service_detail_api"),
    path("repair/api/intake/", repair_intake_api.intake_options, name="repair_intake_options"),
    path("repair/api/intake/clients/", repair_intake_api.intake_clients, name="repair_intake_clients"),
    path("repair/api/intake/clients/<int:client_id>/devices/", repair_intake_api.intake_client_devices, name="repair_intake_client_devices"),
    path("repair/api/intake/orders/", repair_intake_api.intake_create, name="repair_intake_create"),
    path("repair/api/orders/<int:pk>/agreed-price/", repair_customer_finance_api.agreed_price, name="repair_react_order_agreed_price_api"),
    path("repair/api/orders/<int:pk>/final-price/", repair_customer_finance_api.final_price, name="repair_react_order_final_price_api"),
    path("repair/api/orders/<int:pk>/complete/", repair_customer_finance_api.complete, name="repair_react_order_complete_api"),
    path("repair/api/orders/<int:pk>/payments/", repair_customer_finance_api.payment, name="repair_react_order_payment_api"),
    path("repair/api/orders/<int:pk>/issue/", repair_issue_api.issue, name="repair_react_order_issue_api"),
    path("repair/api/orders/<int:pk>/parts/", repair_part_api.parts, name="repair_react_order_parts_api"),
    path("repair/api/orders/<int:pk>/parts/available/", repair_part_api.available, name="repair_react_order_parts_available_api"),
    path("repair/api/orders/<int:pk>/parts/install/", repair_part_api.install, name="repair_react_order_parts_install_api"),
    path("repair/api/orders/<int:pk>/parts/<int:usage_pk>/return/", repair_part_api.return_item, name="repair_react_order_parts_return_api"),
    path("repair/api/orders/<int:pk>/tasks/", repair_task_api.tasks, name="repair_react_tasks_api"),
    path("repair/api/orders/<int:pk>/tasks/<int:task_pk>/actions/", repair_task_api.task_action, name="repair_react_task_action_api"),
    path("repair/api/orders/<int:pk>/work-agreement/", repair_work_agreement_api.agreement, name="repair_react_work_agreement_api"),
    path("orders/<int:pk>/edit/", repair_document_views.order_edit, name="order_edit"),
    path("orders/<int:pk>/receipt/", repair_document_views.receipt, name="receipt"),
    path("orders/<int:pk>/act/", repair_document_views.act, name="act"),
    path("orders/<int:pk>/warranty/", repair_document_views.warranty, name="warranty"),
]
