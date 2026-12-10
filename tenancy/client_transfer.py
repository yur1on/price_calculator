"""Read and validate a workshop's client import without writing anything."""

import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from xml.etree.ElementTree import ParseError
from xml.parsers import expat
from zipfile import BadZipFile, ZipFile

from django.core.exceptions import ValidationError
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from crm.forms import ClientForm
from crm.models import CRMClient, normalize_phone

from .models import RepairClientCreationOperation


FIELDS = {
    "name": ("Имя", "имя клиента", "фио", "клиент", "name", "full name", "contact name"),
    "phone": ("Телефон", "телефон клиента", "номер телефона", "мобильный", "phone", "mobile"),
    "additional_phone": ("Дополнительный телефон", "телефон 2", "additional phone", "alternate phone"),
    "email": ("Email", "e-mail", "электронная почта", "почта"),
    "source": ("Источник", "откуда узнал", "source"),
    "city": ("Город", "city"),
    "note": ("Заметка", "заметки", "комментарий", "note", "notes", "comment"),
}
REQUIRED = {"name", "phone"}
MAX_ROWS = 1000
MAX_COLUMNS = 50
MAX_BYTES = 2 * 1024 * 1024
MAX_XML_BYTES = 24 * 1024 * 1024


def read_file(upload):
    if upload is None or upload.size > MAX_BYTES:
        raise ValidationError("Выберите файл CSV или XLSX размером до 2 МБ.")
    data = upload.read(MAX_BYTES + 1)
    if not data or len(data) > MAX_BYTES:
        raise ValidationError("Выберите непустой файл размером до 2 МБ.")
    extension = Path(upload.name).suffix.lower()
    try:
        if extension == ".csv":
            rows = _csv(data)
        elif extension == ".xlsx":
            rows = _xlsx(data)
        else:
            raise ValidationError("Поддерживаются только файлы CSV и XLSX.")
        headers = next(rows, ())
        if not any(headers):
            raise ValidationError("В первой строке файла должны быть названия столбцов.")
        if any(label is None for label in headers):
            raise ValidationError("Названия столбцов должны быть текстом.")
        if len(headers) > MAX_COLUMNS:
            raise ValidationError(f"В файле может быть до {MAX_COLUMNS} столбцов.")
        records = []
        with closing(rows):
            for number, row in enumerate(rows, 2):
                if number > MAX_ROWS + 1:
                    raise ValidationError(f"Разделите файл на части по {MAX_ROWS} строк данных.")
                if len(row) > len(headers) and any(value != "" for value in row[len(headers):]):
                    raise ValidationError(f"В строке {number} есть данные в столбце без заголовка.")
                if any(value != "" for value in row):
                    records.append((number, row[:len(headers)] + ("",) * max(0, len(headers) - len(row))))
    except (UnicodeError, csv.Error, BadZipFile, InvalidFileException, KeyError, ValueError,
            OSError, ParseError, expat.ExpatError, NotImplementedError, RuntimeError, OverflowError) as exc:
        raise ValidationError("Файл не удалось прочитать. Проверьте формат или сохраните его заново.") from exc

    if not records:
        raise ValidationError("Добавьте хотя бы одну строку данных после заголовков.")
    headers = [label.strip()[:160] or f"Столбец {index + 1}" for index, label in enumerate(headers)]
    return headers, records, hashlib.sha256(data).hexdigest()


def _csv(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        decoded = data.decode("utf-16")
    else:
        try:
            decoded = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            decoded = data.decode("cp1251")
    if "\x00" in decoded:
        raise ValidationError("Файл CSV содержит недопустимые символы.")
    first_line = decoded.splitlines()[0] if decoded else ""
    delimiter = max((";", ",", "\t"), key=lambda char: len(next(csv.reader([first_line], delimiter=char), ())))
    yield from map(tuple, csv.reader(io.StringIO(decoded, newline=""), delimiter=delimiter, strict=True))


def _reject_dtd(*args):
    raise ValidationError("XLSX содержит неподдерживаемые объявления XML.")


def _xlsx(data):
    stream = io.BytesIO(data)
    with ZipFile(stream) as archive:
        entries = archive.infolist()
        if len(entries) > 200 or sum(entry.file_size for entry in entries) > MAX_XML_BYTES:
            raise ValidationError("Содержимое XLSX слишком велико. Разделите файл или сохраните его как CSV.")
        for entry in entries:
            if entry.filename.lower().endswith((".xml", ".rels", ".vml")):
                parser = expat.ParserCreate()
                parser.StartDoctypeDeclHandler = _reject_dtd
                with archive.open(entry) as source:
                    parser.ParseFile(source)
    stream.seek(0)
    workbook = load_workbook(stream, read_only=True, data_only=False, keep_links=False)
    try:
        if not workbook.worksheets:
            raise ValidationError("В книге XLSX нет листов с данными.")
        sheet = workbook.worksheets[0]
        if sheet.max_column and sheet.max_column > MAX_COLUMNS:
            raise ValidationError(f"На первом листе может быть до {MAX_COLUMNS} столбцов.")
        sheet.reset_dimensions()
        for row in sheet.iter_rows(max_col=MAX_COLUMNS + 1):
            values = [None if cell.data_type in {"f", "e"} else (
                "" if cell.value is None else str(cell.value)
            ) for cell in row]
            while values and values[-1] == "":
                values.pop()
            yield tuple(values)
    finally:
        workbook.close()


def suggested_mapping(headers):
    normalized = [label.lower().replace("_", " ").strip() for label in headers]
    result = {}
    for field, labels in FIELDS.items():
        matches = [index for index, label in enumerate(normalized) if label in {item.lower() for item in labels}]
        if len(matches) == 1:
            result[field] = matches[0]
    return result


def validate_mapping(raw, header_count):
    try:
        mapping = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        mapping = None
    if (not isinstance(mapping, dict) or not REQUIRED <= mapping.keys() <= FIELDS.keys()
            or any(type(index) is not int or not 0 <= index < header_count for index in mapping.values())
            or len(set(mapping.values())) != len(mapping)):
        raise ValidationError("Сопоставьте имя и телефон и используйте каждый столбец только один раз.")
    return mapping


def _digest(values):
    canonical = {**values, "phone": normalize_phone(values["phone"])}
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass
class ImportRow:
    number: int
    values: dict
    state: str
    message: str = ""
    form: ClientForm | None = None
    digest: str = ""
    conflict: str = ""

    @property
    def key(self):
        return uuid5(NAMESPACE_URL, f"tehsfera:client-import:v1:{self.digest}")

    def public(self):
        return {"number": self.number, "values": self.values, "state": self.state, "message": self.message}


def import_plan(organization, records, mapping):
    rows, valid = [], []
    for number, cells in records:
        values = {field: cells[mapping[field]] if field in mapping else "" for field in FIELDS}
        row = ImportRow(number, {field: value or "" for field, value in values.items()}, "error")
        rows.append(row)
        if None in values.values():
            row.message = "Замените формулу или ошибку Excel обычным значением."
            continue
        form = ClientForm(values)
        if not form.is_valid():
            row.message = " ".join(f"{FIELDS[field][0]} — {' '.join(errors)}" for field, errors in form.errors.items())
            continue
        phone = normalize_phone(form.cleaned_data["phone"])
        if not phone or len(phone) > CRMClient._meta.get_field("normalized_phone").max_length:
            row.message = "Укажите телефон с корректным количеством цифр."
            continue
        if len(form.cleaned_data["note"]) > 32767:
            row.message = "Заметка слишком длинная для формата Excel."
            continue
        row.values = form.cleaned_data
        row.form = form
        row.digest = _digest(row.values)
        valid.append((row, phone))

    phone_groups = defaultdict(list)
    existing_digests = set()
    phones = {phone for _, phone in valid}
    for client in CRMClient.objects.filter(organization=organization, normalized_phone__in=phones).order_by("pk").values(
        "id", "normalized_phone", *FIELDS,
    ).iterator(chunk_size=1000):
        existing_digests.add(_digest({field: client[field].strip() for field in FIELDS}))
        phone_groups[client["normalized_phone"]].append((client["id"], client["name"]))
    previous_keys = set(RepairClientCreationOperation.objects.filter(
        organization=organization, operation_key__in={row.key for row, _ in valid},
    ).values_list("operation_key", flat=True))
    file_rows = {phone: set() for phone in phones}
    for row, phone in valid:
        file_rows[phone].add(row.digest)

    seen = set()
    for row, phone in valid:
        if row.key in previous_keys or row.digest in existing_digests:
            row.state, row.message = "existing", "Такая запись уже есть в базе или уже была импортирована."
        elif row.digest in seen:
            row.state, row.message = "skipped", "Такая же строка уже есть в этом файле."
        elif phone_groups[phone] or len(file_rows[phone]) > 1:
            matches = phone_groups[phone]
            row.state = "conflict"
            row.conflict = hashlib.sha256(json.dumps(matches, ensure_ascii=False).encode()).hexdigest()
            names = ", ".join(name for _, name in matches[:3])
            row.message = f"Этот номер уже используют: {names}." if names else "Этот номер повторяется в файле."
            if len(matches) > 3:
                row.message += f" Всего совпадений: {len(matches)}."
        else:
            row.state = "ready"
        seen.add(row.digest)
    return rows


def report(rows):
    return {"rows": [row.public() for row in rows], "counts": dict(Counter(row.state for row in rows))}
