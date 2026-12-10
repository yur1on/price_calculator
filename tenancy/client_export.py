"""Tenant-scoped XLSX downloads for customer contacts and repair history."""

from datetime import datetime
from decimal import Decimal
from tempfile import SpooledTemporaryFile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import connection, transaction
from django.db.models import Case, CharField, F, When
from django.http import FileResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from crm.models import CRMClient, CRMDevice, CRMOrder

from .client_transfer import FIELDS
from .order_services import orders_for_organization


CONTACT_HEADERS = tuple(labels[0] for labels in FIELDS.values())
CONTACT_WIDTHS = (27, 22, 24, 30, 24, 20, 54)


def _sheet(workbook, title, headers, widths, rows, *, zone=None):
    sheet = workbook.create_sheet(title)
    sheet.freeze_panes = "A2"
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="25458D")
    headings = [WriteOnlyCell(sheet, value=header) for header in headers]
    for heading in headings:
        heading.font = header_font
        heading.fill = header_fill
        heading.alignment = Alignment(vertical="center")
    sheet.append(headings)

    last_row = 1
    for last_row, row in enumerate(rows, 2):
        cells = []
        for value in row:
            if isinstance(value, str):
                cell = WriteOnlyCell(sheet, value=ILLEGAL_CHARACTERS_RE.sub("", value))
                cell.data_type = "s"
            elif isinstance(value, datetime):
                cell = WriteOnlyCell(sheet, value=timezone.make_naive(value, zone))
                cell.number_format = "yyyy-mm-dd hh:mm:ss"
            else:
                cell = WriteOnlyCell(sheet, value=value)
                if isinstance(value, Decimal):
                    cell.number_format = "#,##0.00"
            cells.append(cell)
        sheet.append(cells)
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{last_row}"


def _history_sheets(workbook, organization):
    try:
        zone = ZoneInfo(organization.time_zone)
    except ZoneInfoNotFoundError:
        zone = timezone.get_default_timezone()
    clients = CRMClient.objects.filter(organization=organization).order_by("pk")
    devices = CRMDevice.objects.filter(client__organization=organization).order_by("pk")
    orders = orders_for_organization(organization).annotate(
        display_status=Case(
            When(workflow_status__organization=organization, then=F("workflow_status__name")),
            output_field=CharField(),
        ),
    ).order_by("accepted_at", "pk")

    _sheet(
        workbook, "Клиенты", ("ID клиента", *CONTACT_HEADERS), (17, *CONTACT_WIDTHS),
        ((str(pk), *contact) for pk, *contact in clients.values_list("pk", *FIELDS).iterator(chunk_size=2000)),
    )
    _sheet(
        workbook, "Устройства",
        ("ID устройства", "ID клиента", "Тип устройства", "Бренд", "Модель", "Серийный номер", "IMEI",
         "Цвет", "Состояние", "Комплектность", "Заметка"),
        (17, 17, 20, 20, 25, 24, 22, 18, 38, 36, 48),
        (
            (str(pk), str(client_id), *details)
            for pk, client_id, *details in devices.values_list(
                "pk", "client_id", "device_type", "brand", "model", "serial_number", "imei",
                "color", "condition", "included_items", "note",
            ).iterator(chunk_size=2000)
        ),
    )
    status_labels = dict(CRMOrder.Status.choices)
    type_labels = dict(CRMOrder.Type.choices)
    _sheet(
        workbook, "Ремонты",
        ("ID ремонта", "Номер заказа", "ID клиента", "ID устройства", "Тип заказа", "Статус",
         f"Принят ({zone})", f"Готов ({zone})", f"Выдан ({zone})", "Неисправность", "Результат диагностики",
         "Состояние при приёме", "Комплектность при приёме", "Гарантия, дней", "Итоговая стоимость", "Оплачено"),
        (17, 18, 17, 18, 18, 23, 30, 30, 30, 48, 48, 38, 36, 20, 24, 18),
        (
            (str(pk), number, str(client_id), str(device_id), type_labels.get(order_type, order_type),
             display_status or status_labels.get(status, status), *details)
            for pk, number, client_id, device_id, order_type, status, display_status, *details in orders.values_list(
                "pk", "number", "client_id", "device_id", "order_type", "status", "display_status",
                "accepted_at", "ready_at", "issued_at", "issue_description", "diagnostic_result",
                "condition_on_intake", "accessories_on_intake", "warranty_days", "final_price", "paid_amount",
            ).iterator(chunk_size=2000)
        ),
        zone=zone,
    )


def download_clients(organization, *, include_history=False):
    workbook = Workbook(write_only=True)
    if include_history:
        # The export sets the snapshot when it opens the transaction. A caller
        # that already started a transaction controls its isolation level.
        own_postgresql_transaction = connection.vendor == "postgresql" and connection.get_autocommit()
        with transaction.atomic():
            if own_postgresql_transaction:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            _history_sheets(workbook, organization)
        filename = f"repair-history-{organization.slug}.xlsx"
    else:
        rows = CRMClient.objects.filter(organization=organization).order_by("pk").values_list(*FIELDS)
        _sheet(workbook, "Клиенты", CONTACT_HEADERS, CONTACT_WIDTHS, rows.iterator(chunk_size=2000))
        filename = f"clients-{organization.slug}.xlsx"

    stream = SpooledTemporaryFile(max_size=2 * 1024 * 1024)
    try:
        workbook.save(stream)
        stream.seek(0)
        return FileResponse(
            stream, as_attachment=True, filename=filename,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except BaseException:
        stream.close()
        raise
