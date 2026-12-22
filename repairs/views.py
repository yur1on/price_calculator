# repairs/views.py



from __future__ import annotations
import logging
from urllib.parse import urlencode
from functools import wraps
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, Paginator
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import List

from django.http import Http404, HttpResponse
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import FieldDoesNotExist
from django.core.signing import BadSignature, SignatureExpired
from django.core import signing
from django.db import transaction
from django.db.models import Q, Sum, Count
from django.db.models.functions import Lower
from django.shortcuts import render, get_object_or_404, redirect
from django.utils import timezone

from .forms import BookingForm
from .models import (
    PhoneBrand,
    PhoneModel,
    RepairType,
    ModelRepairPrice,
    Appointment,
    AppointmentItem,
    WorkingHour,
    ReferralPartner,
    ReferralRedemption,
)
from .booking_capacity import CapacitySnapshot, lock_day, slot_is_available
logger = logging.getLogger(__name__)
MAX_BOOK_AHEAD_DAYS = int(getattr(settings, "REPAIRS_MAX_BOOK_AHEAD_DAYS", 30))
BOOKING_SUCCESS_TOKEN_SALT = "repairs.booking_success"
BOOKING_SUCCESS_TOKEN_MAX_AGE = 60 * 60 * 24 * 30
BOOKING_SUCCESS_EXTRA_REPAIR_DISCOUNT = Decimal("30.00")
BOOKING_SUCCESS_EXTRA_REPAIR_LOW_PRICE_DISCOUNT = Decimal("20.00")
BOOKING_SUCCESS_EXTRA_REPAIR_LOW_PRICE_THRESHOLD = Decimal("80.00")
# ---------- утилиты ----------


def _make_booking_success_token(appointment_id: int) -> str:
    return signing.dumps({"appointment_id": appointment_id}, salt=BOOKING_SUCCESS_TOKEN_SALT)


def _is_valid_booking_success_token(token: str | None, appointment_id: int) -> bool:
    if not token:
        return False
    try:
        payload = signing.loads(
            token,
            salt=BOOKING_SUCCESS_TOKEN_SALT,
            max_age=BOOKING_SUCCESS_TOKEN_MAX_AGE,
        )
    except (BadSignature, SignatureExpired):
        return False
    return payload.get("appointment_id") == appointment_id


def _normalize_repair_text(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def _is_display_repair(repair_type: RepairType) -> bool:
    text = _normalize_repair_text(f"{repair_type.name} {repair_type.slug}")
    markers = (
        "диспле",
        "экран",
        "тачскрин",
        "screen",
        "display",
    )
    return any(marker in text for marker in markers)


def _extra_repair_discount(price: Decimal) -> Decimal:
    price_value = Decimal(price or 0).quantize(Decimal("0.01"))
    discount = (
        BOOKING_SUCCESS_EXTRA_REPAIR_LOW_PRICE_DISCOUNT
        if price_value < BOOKING_SUCCESS_EXTRA_REPAIR_LOW_PRICE_THRESHOLD
        else BOOKING_SUCCESS_EXTRA_REPAIR_DISCOUNT
    )
    return min(discount, price_value).quantize(Decimal("0.01"))


def _should_exclude_extra_repair(candidate: RepairType, current_repair_type: RepairType) -> bool:
    if candidate.pk == current_repair_type.pk:
        return True
    if _is_display_repair(candidate) and _is_display_repair(current_repair_type):
        return True
    return False


def _get_extra_repairs_for_model(
    phone_model: PhoneModel,
    current_repair_type: RepairType,
    excluded_slugs: set[str] | None = None,
) -> list[dict]:
    extra_repairs = []
    excluded = set(excluded_slugs or set())
    excluded.add(current_repair_type.slug)
    related_prices = (
        ModelRepairPrice.objects
        .filter(phone_model=phone_model, is_active=True)
        .exclude(repair_type__slug__in=excluded)
        .select_related("repair_type")
        .order_by("repair_type__name")
    )
    for price_entry in related_prices:
        if _should_exclude_extra_repair(price_entry.repair_type, current_repair_type):
            continue
        discount_amount = _extra_repair_discount(price_entry.price)
        discounted_price = max(
            Decimal("0.00"),
            (price_entry.price - discount_amount).quantize(Decimal("0.01")),
        )
        extra_repairs.append({
            "name": price_entry.repair_type.name,
            "price": price_entry.price,
            "discounted_price": discounted_price,
        })
    return extra_repairs


def _build_booking_selection(
    request,
    model: PhoneModel,
    primary_repair_type: RepairType,
) -> dict:
    requested_extra_slugs = []
    values = request.POST.getlist("extra_repairs") if request.method == "POST" else request.GET.getlist("extra_repairs")
    for slug in values:
        cleaned = (slug or "").strip()
        if cleaned and cleaned != primary_repair_type.slug and cleaned not in requested_extra_slugs:
            requested_extra_slugs.append(cleaned)

    primary_price_entry = (
        ModelRepairPrice.objects
        .filter(phone_model=model, repair_type=primary_repair_type, is_active=True)
        .select_related("repair_type")
        .first()
    )
    primary_price = primary_price_entry.price if primary_price_entry else Decimal("0.00")
    primary_duration = primary_price_entry.duration_min if primary_price_entry else primary_repair_type.default_duration_min

    available_extra_entries = list(
        ModelRepairPrice.objects
        .filter(phone_model=model, is_active=True)
        .select_related("repair_type")
        .order_by("repair_type__name")
    )
    available_extra_entries = [
        item for item in available_extra_entries
        if not _should_exclude_extra_repair(item.repair_type, primary_repair_type)
    ]
    extras_by_slug = {item.repair_type.slug: item for item in available_extra_entries}
    selected_extra_entries = [extras_by_slug[slug] for slug in requested_extra_slugs if slug in extras_by_slug]
    selected_extra_slugs = [item.repair_type.slug for item in selected_extra_entries]

    combo_discount = sum(
        (_extra_repair_discount(item.price) for item in selected_extra_entries),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"))
    total_price = (
        primary_price + sum((item.price for item in selected_extra_entries), Decimal("0.00"))
    ).quantize(Decimal("0.01"))
    subtotal = max(
        Decimal("0.00"),
        (total_price - combo_discount).quantize(Decimal("0.01")),
    )

    selected_names = [primary_repair_type.name] + [item.repair_type.name for item in selected_extra_entries]
    total_duration = int(primary_duration or 0) + sum(int(item.duration_min or 0) for item in selected_extra_entries)

    extra_options = []
    for item in available_extra_entries:
        discount_amount = _extra_repair_discount(item.price)
        discounted_price = max(
            Decimal("0.00"),
            (item.price - discount_amount).quantize(Decimal("0.01")),
        )
        total_with_extra = int(primary_duration or 0) + int(item.duration_min or 0)
        is_available_online = total_with_extra <= 560
        extra_options.append({
            "slug": item.repair_type.slug,
            "name": item.repair_type.name,
            "price": item.price,
            "discount_amount": discount_amount,
            "discounted_price": discounted_price,
            "selected": item.repair_type.slug in selected_extra_slugs,
            "duration_min": item.duration_min,
            "is_available_online": is_available_online,
        })

    return {
        "primary_price": primary_price,
        "primary_duration": int(primary_duration or 0),
        "selected_names": selected_names,
        "selected_extra_slugs": selected_extra_slugs,
        "selected_extra_entries": selected_extra_entries,
        "services_count": len(selected_names),
        "total_price": total_price,
        "total_duration": total_duration,
        "combo_discount": combo_discount,
        "subtotal": subtotal,
        "extra_options": extra_options,
    }



# ---------- UNIVERSAL NAME PARSING & SORT KEY (with GT grouping) ----------

_num_re = re.compile(r"\d+")
_paren_re = re.compile(r"\([^)]*\)")

# --- iPhone: отдельная логика поколений ---
_apple_brand_re   = re.compile(r"\b(apple|iphone)\b", re.I)
_apple_digits_re  = re.compile(r"\b(\d{1,2})\b")
_apple_suffix_s_re= re.compile(r"\b(\d{1,2})\s*s\b|\b(\d{1,2})s\b", re.I)
_apple_x_family_re= re.compile(r"\bx(r|s)?\b", re.I)

def _apple_key(name: str, brand: str):
    name_lc, brand_lc = (name or "").lower(), (brand or "").lower()
    if not (_apple_brand_re.search(name_lc) or _apple_brand_re.search(brand_lc)):
        return None

    gen, hint = None, ""
    m = _apple_x_family_re.search(name_lc)
    if m:
        gen = 10
        hint = {"r": "xr", "s": "xs"}.get((m.group(1) or "").lower(), "x")

    if gen is None:
        sfx = _apple_suffix_s_re.search(name_lc)
        if sfx:
            gen = int((sfx.group(1) or sfx.group(2)))
            hint = "s"

    if gen is None:
        d = _apple_digits_re.search(name_lc)
        if d:
            gen = int(d.group(1))

    vmap = {
        "pro max": 0, "ultra":1, "pro":2, "plus":3, "max":4,
        "xs":5, "xr":6, "s":7, "se":8, "mini":9, "c":10, "x":11, "":12,
    }
    variant = ""
    t = name_lc
    if   "pro max" in t: variant = "pro max"
    elif "pro"     in t: variant = "pro"
    elif "plus"    in t: variant = "plus"
    elif "max"     in t: variant = "max"
    elif "mini"    in t: variant = "mini"
    elif re.search(r"\bse\b", t): variant = "se"
    elif re.search(r"\bc\b", t):  variant = "c"
    if not variant and hint: variant = hint

    if gen is None:
        return (2, 1, 0, name_lc)  # яблочные «без поколения» в хвост яблочной группы

    return (1, -gen, vmap.get(variant, 12), name_lc)

# --- вариативность (универсально) ---
_VARIANT_RANKS = {
    "ultra":0, "pro max":1, "pro+":2, "pro plus":2, "pro":3,
    "max":4, "plus":5, "edge":6, "player":7, "prime":8,
    "s":9, "fe":10, "se":11, "lite":12, "core":13, "5g":14, "base":15
}

def _variant_rank(text_lc: str, suffix_after_number: str = "") -> int:
    toks = set()
    suf = (suffix_after_number or "").lower()
    if suf in {"s","e"}:
        toks.add(suf)
    t = f" {text_lc} "
    if " ultra" in t: toks.add("ultra")
    if " pro max" in t: toks.add("pro max")
    if " pro+" in t or " pro plus" in t: toks.add("pro+")
    if re.search(r"\bpro\b", t): toks.add("pro")
    if re.search(r"\bmax\b", t): toks.add("max")
    if re.search(r"\bplus\b", t) or "+" in t: toks.add("plus")
    if re.search(r"\bedge\b", t): toks.add("edge")
    if re.search(r"\bplayer\b", t): toks.add("player")
    if re.search(r"\bprime\b", t): toks.add("prime")
    if re.search(r"\bfe\b", t): toks.add("fe")
    if re.search(r"\bse\b", t): toks.add("se")
    if re.search(r"\blite\b", t): toks.add("lite")
    if re.search(r"\bcore\b", t): toks.add("core")
    if re.search(r"\b5g\b", t): toks.add("5g")
    if not toks:
        toks.add("base")
    return min(_VARIANT_RANKS.get(x, 99) for x in toks)

def _normalize_name(name: str) -> str:
    base = _paren_re.sub(" ", name or "")
    base = re.sub(r"[^\w\+\- ]+", " ", base, flags=re.U)
    base = re.sub(r"\s+", " ", base).strip()
    return base

def _parse_family_number(text: str):
    """
    ('family', number:int, suffix_after_number:str) | (None,None,None)
    понимает: A52s, C30s, Narzo 70 Pro, GT Neo 5 240W, Galaxy A 53, 14 Pro, ...
    """
    s = _normalize_name(text).lower()

    # слитно: 'a52s', 'c30s', 'x50m'
    m = re.search(r"\b([a-z]+)(\d{1,3})([a-z]{1,2})?\b", s)
    if m:
        return (m.group(1), int(m.group(2)), m.group(3) or "")

    # двусловная семья перед числом: 'gt neo 5', 'galaxy a 53'
    m = re.search(r"\b([a-z]+)\s+([a-z]+)\s+(\d{1,3})\b", s)
    if m:
        return (f"{m.group(1)} {m.group(2)}", int(m.group(3)), "")

    # одно слово перед числом: 'narzo 70', 'note 60x'
    m = re.search(r"\b([a-z]+)\s+(\d{1,3})([a-z]{1,2})?\b", s)
    if m:
        return (m.group(1), int(m.group(2)), m.group(3) or "")

    # «14 Pro»
    m = re.search(r"\b(\d{1,3})\b", s)
    if m:
        return ("", int(m.group(1)), "")

    return (None, None, None)

# --- НОВОЕ: извлекаем primary/subfamily, чтобы склеить GT и GT Neo ---
def _family_primary_sub(fam: str) -> tuple[str,str]:
    if not fam:
        return ("", "")
    parts = fam.split()
    if len(parts) == 1:
        return (parts[0], "")
    # Спец-правила, чтобы группы выглядели «ожидаемо»
    if parts[0] == "gt":
        # 'gt neo', 'gt master' => primary 'gt', sub: 'neo' | 'master'
        return ("gt", " ".join(parts[1:]))
    if parts[0] == "galaxy" and len(parts) >= 2:
        # у Samsung хотим группировку по A/S/… (а не по слову 'galaxy')
        return (parts[1], " ".join(parts[2:]))
    # общее эвристическое правило
    if len(parts[-1]) <= 3:
        return (parts[-1], " ".join(parts[:-1]))
    return (parts[0], " ".join(parts[1:]))

def _subfamily_rank(primary: str, sub: str) -> int:
    sub = (sub or "").strip()
    if primary == "gt":
        # base GT (пустой sub) → затем GT Neo → затем GT Master → прочее
        table = {"": 0, "neo": 1, "master": 2}
        return table.get(sub, 3)
    return 0

def _family_order_key(primary: str) -> tuple:
    """
    Порядок групп сверху: короткие серии + 'gt', затем прочие по алфавиту.
    Пустую семью ('') отправляем в самый низ (для «14 Pro» и т.п.).
    """
    if not primary:
        return (9, "zzz")
    simple = (
        bool(re.fullmatch(r"[a-z]{1,2}", primary)) or
        primary in {"gt"}
    )
    return (0 if simple else 1, primary)

def _model_sort_key(m: PhoneModel):
    """
    1) iPhone — по поколению (X=10) ↓, затем вариант.
    2) Остальные — primary-семья → подсемейство (для GT) → номер ↓ → «сила» варианта → имя.
    3) Без числа — в хвост по имени.
    """
    name = (m.name or "").strip()
    brand = getattr(m.brand, "name", "") or ""
    name_lc = name.lower()

    # iPhone как раньше
    apple_key = _apple_key(name, brand)
    if apple_key is not None:
        return apple_key

    fam, num, suf = _parse_family_number(name)
    if num is not None:
        primary, sub = _family_primary_sub(fam or "")
        var_rank = _variant_rank(name_lc, suf)
        return (0, _family_order_key(primary), _subfamily_rank(primary, sub), -num, var_rank, name_lc)

    # fallback, если совсем без чисел
    mnum = _num_re.search(_normalize_name(name))
    has_num = 0 if mnum else 1
    num = int(mnum.group()) if mnum else -1
    return (3, (9, "zzz"), -num, 99, name_lc)

def _natural_key(s: str):
    """Ключ для натуральной сортировки: 'Model 2' < 'Model 10'."""
    return [int(t) if t.isdigit() else (t or "").lower() for t in re.split(r"(\d+)", s or "")]

def _parse_date_or(default_date: date, value: str | None) -> date:
    try:
        return datetime.fromisoformat(value).date() if value else default_date
    except ValueError:
        return default_date

# ---------- шаг 1: бренды ----------

CATALOG_LABELS = {"phone": "телефонов", "tablet": "планшетов", "watch": "смарт-часов"}


def brand_list(request):
    """Список брендов по выбранной категории ?cat=phone|tablet|watch."""
    choices = list(PhoneModel.CATEGORY_CHOICES)
    valid = {k for k, _ in choices}
    sel = request.GET.get("cat")
    if sel not in valid:
        sel = "phone"

    brands = (
        PhoneBrand.objects
        .filter(models__category=sel)
        .distinct()
        .annotate(name_lc=Lower("name"))
        .order_by("name_lc", "name")
    )

    return render(request, "repairs/brand_list.html", {
        "brands": brands,
        "categories": choices,
        "selected_cat": sel,
        "device_label": CATALOG_LABELS[sel],
    })


def home(request):
    choices = list(PhoneModel.CATEGORY_CHOICES)
    valid = {k for k, _ in choices}
    sel = request.GET.get("cat")
    if sel not in valid:
        sel = "phone"
    brands = (
        PhoneBrand.objects
        .filter(models__category=sel)
        .distinct()
        .annotate(name_lc=Lower("name"))
        .order_by("name_lc", "name")
    )

    return render(request, "repairs/home.html", {
        "brands": brands,
        "categories": choices,
        "selected_cat": sel,
        "is_homepage": True,
    })

# ---------- шаг 2: модели бренда ----------

def model_list(request, brand_slug: str):
    """Список моделей бренда: плитка/список, поиск, пагинация."""
    brand = get_object_or_404(PhoneBrand, slug=brand_slug)

    choices = list(PhoneModel.CATEGORY_CHOICES)
    valid = {k for k, _ in choices}
    sel = request.GET.get("cat")
    if sel not in valid:
        sel = "phone"

    view_mode = (request.GET.get("view") or "grid").lower()  # grid | list
    if view_mode not in {"grid", "list"}:
        view_mode = "grid"

    q = (request.GET.get("q") or "").strip()

    qs = brand.models.filter(category=sel)
    if q:
        qs = qs.filter(name__icontains=q)

    models_qs = list(qs.order_by())  # сбрасываем Meta.ordering
    if not q:
        models_qs.sort(key=_model_sort_key)
    else:
        models_qs.sort(key=lambda m: _natural_key(m.name))

    paginator = Paginator(models_qs, 80)
    base_path = reverse("repairs:model_list", kwargs={"brand_slug": brand.slug})

    def page_url(number, *, mode=None, include_view=True):
        params = {"cat": sel}
        selected_mode = view_mode if mode is None else mode
        if include_view and selected_mode != "grid":
            params["view"] = selected_mode
        if q:
            params["q"] = q
        if number > 1:
            params["page"] = number
        return f"{base_path}?{urlencode(params)}"

    raw_page = request.GET.get("page")
    if raw_page is None:
        page_number = 1
    elif not re.fullmatch(r"[1-9][0-9]*", raw_page):
        raise Http404("Некорректный номер страницы")
    else:
        try:
            page_number = int(raw_page)
        except ValueError as exc:
            raise Http404("Некорректный номер страницы") from exc
        if page_number == 1:
            return redirect(page_url(1))

    try:
        page_obj = paginator.page(page_number)
    except EmptyPage as exc:
        raise Http404("Страница вне диапазона") from exc

    canonical_path = page_url(page_number, include_view=False) if page_number > 1 else f"{base_path}?cat={sel}"

    return render(request, "repairs/model_list.html", {
        "brand": brand,
        "device_label": CATALOG_LABELS[sel],
        "categories": choices,
        "selected_cat": sel,
        "view_mode": view_mode,
        "q": q,
        "page_obj": page_obj,
        "canonical_url": request.build_absolute_uri(canonical_path),
        "grid_url": page_url(page_number, mode="grid"),
        "list_url": page_url(page_number, mode="list"),
        "page_links": [
            {"number": number, "url": page_url(number), "current": number == page_number}
            for number in paginator.page_range
        ],
        "previous_url": page_url(page_number - 1) if page_obj.has_previous() else None,
        "next_url": page_url(page_number + 1) if page_obj.has_next() else None,
        "models": page_obj.object_list,  # совместимо с вашим циклом
    })
# ---------- шаг 3: услуги/цены модели ----------

def repair_list(request, brand_slug: str, model_slug: str):
    """Показать список типов ремонта и цен для выбранной модели (отсортировано по названию услуги)."""
    brand = get_object_or_404(PhoneBrand, slug=brand_slug)
    model = get_object_or_404(PhoneModel, brand=brand, slug=model_slug)
    prices = (
        ModelRepairPrice.objects
        .filter(phone_model=model, is_active=True)
        .select_related("repair_type")
        .order_by("repair_type__name")
    )
    return render(request, "repairs/repair_list.html", {
        "brand": brand,
        "model": model,
        "prices": prices,
    })

# ---------- слоты и бронь ----------

from datetime import date, datetime, timedelta
from typing import List
from django.conf import settings
from django.utils import timezone

def get_available_slots(
    phone_model: "PhoneModel",
    repair_type: "RepairType",
    days: int = 7,
    start_date: date | None = None,
    tz=None,
) -> List[datetime]:
    """
    Возвращает список ДАТ/ВРЕМЕН (aware datetime) возможных стартов записи.
    Полная длительность услуги должна помещаться в WorkingHour; workload
    проверяется также по единому прогнозу загрузки. Snapshot живёт
    только в этом вызове, SQL внутри цикла слотов не выполняется.
    """
    # --- 1) Длительность услуги ---
    try:
        price_entry = ModelRepairPrice.objects.get(
            phone_model=phone_model, repair_type=repair_type, is_active=True
        )
        duration_min = price_entry.duration_min
    except ModelRepairPrice.DoesNotExist:
        duration_min = repair_type.default_duration_min
    if not duration_min:
        return []
    workload_minutes = int(duration_min)
    service_duration = timedelta(minutes=workload_minutes)

    # --- 2) Сетка коротких окон приёма ---
    step_min = int(settings.BOOKING_INTAKE_SLOT_MINUTES)
    step = timedelta(minutes=max(1, step_min))

    # --- 3) TZ/сейчас/стартовая дата ---
    tz = tz or timezone.get_current_timezone()
    now = timezone.localtime(timezone.now(), tz)
    if start_date is None:
        start_date = now.date()

    # Clamp before querying/projecting: calendar padding is not bookable time.
    end_date = min(start_date + timedelta(days=days - 1),
                   now.date() + timedelta(days=MAX_BOOK_AHEAD_DAYS))
    start_date = max(start_date, now.date())
    if end_date < start_date:
        return []
    snapshot = CapacitySnapshot(now.date(), end_date)
    working_hours = snapshot.working_hours

    slots: List[datetime] = []
    seen_slots = set()

    # --- 6) Проход по дням ---
    for day_offset in range((end_date - start_date).days + 1):
        current_date = start_date + timedelta(days=day_offset)
        weekday = current_date.weekday()
        day_hours = [wh for wh in working_hours if wh.weekday == weekday]
        if not day_hours:
            continue

        for wh in day_hours:
            # Рабочее окно дня
            day_start_naive = datetime.combine(current_date, wh.start)
            day_end_naive = datetime.combine(current_date, wh.end)
            day_start = timezone.make_aware(day_start_naive, tz)
            day_end = timezone.make_aware(day_end_naive, tz)

            # Старт итерации — ближайшая точка сетки ≥ day_start
            # (чтобы шаг сетки был ровно по N минут от начала дня)
            # Привяжем сетку к началу рабочего окна:
            first_slot = day_start
            # Если нужно привязать сетку к «круглому часу», раскомментируй:
            # first_slot = (day_start.replace(minute=0, second=0, microsecond=0)
            #               + (((day_start - day_start.replace(minute=0, second=0, microsecond=0))
            #                   // step) * step))

            current_slot = first_slot
            while True:
                slot_start = current_slot

                # Не показываем прошлое
                if slot_start < now:
                    current_slot += step
                    # проверка выхода за рабочее окно сделана после вычисления end
                    # но здесь тоже можно сэкономить:
                    if current_slot >= day_end:
                        break
                    continue

                slot_end = slot_start + service_duration

                # Слот должен полностью влезать в рабочее окно
                if slot_end > day_end:
                    break  # дальше только позже — тоже выйдет за окно

                if slot_start not in seen_slots and snapshot.slot_is_available(
                    slot_start,
                    workload_minutes,
                    service_duration_minutes=workload_minutes,
                ):
                    slots.append(slot_start)
                    seen_slots.add(slot_start)

                # Следующий шаг по сетке
                current_slot += step

    return slots

def slot_select(request, brand_slug: str, model_slug: str, repair_slug: str):
    """
    Месячный календарь (до 6 недель) с лимитом записи на MAX_BOOK_AHEAD_DAYS вперёд,
    скрытием полностью «прошедших» верхних недель и скрытием дней до сегодня в первой видимой неделе.

    ДОП: если длительность услуги > 560 мин — онлайн-запись недоступна (редирект на список услуг).
    """
    brand = get_object_or_404(PhoneBrand, slug=brand_slug)
    model = get_object_or_404(PhoneModel, brand=brand, slug=model_slug)
    repair_type = get_object_or_404(RepairType, slug=repair_slug)

    # --- Проверка длительности: > 560 мин — запись только по согласованию ---
    try:
        price_entry = ModelRepairPrice.objects.get(
            phone_model=model, repair_type=repair_type, is_active=True
        )
        effective_duration_min = price_entry.duration_min
    except ModelRepairPrice.DoesNotExist:
        effective_duration_min = repair_type.default_duration_min

    if not effective_duration_min:
        messages.info(request, "Для этой услуги не указана длительность. Запись возможна только по согласованию.")
        return redirect("repairs:repair_list", brand_slug=brand.slug, model_slug=model.slug)

    if effective_duration_min and effective_duration_min > 560:
        messages.info(
            request,
            "Запись на эту услугу возможна только по согласованию. Позвоните нам, пожалуйста."
        )
        return redirect("repairs:repair_list", brand_slug=brand.slug, model_slug=model.slug)

    tz = timezone.get_current_timezone()
    today = timezone.localdate()

    # Скользящее окно записи: максимум на N дней вперёд
    limit_date = today + timedelta(days=MAX_BOOK_AHEAD_DAYS)
    limit_month_start = limit_date.replace(day=1)
    current_month_start = today.replace(day=1)

    # month=YYYY-MM (например, 2025-08)
    month_str = request.GET.get("month")
    if month_str:
        try:
            y, m = month_str.split("-")
            month_start = date(int(y), int(m), 1)
        except Exception:
            month_start = current_month_start
    else:
        month_start = current_month_start

    # Не даём уйти дальше лимитного месяца
    if month_start > limit_month_start:
        month_start = limit_month_start
    elif month_start < current_month_start:
        month_start = current_month_start

    # Сетка начинается с понедельника той недели, где находится 1-е число
    first_weekday = 0  # Пн
    offset = (month_start.weekday() - first_weekday) % 7
    grid_start = month_start - timedelta(days=offset)

    # Собираем слоты на 6 недель (42 дня) от grid_start
    days_span = 42
    all_slots = get_available_slots(
        model, repair_type, days=days_span, start_date=grid_start, tz=tz
    )

    # Группируем по датам
    slots_by_date: dict[date, list[datetime]] = {}
    for s in all_slots:
        d = timezone.localtime(s, tz).date()
        slots_by_date.setdefault(d, []).append(s)

    # Формируем 6 недель × 7 дней
    calendar_weeks: list[list[dict]] = []
    for w in range(6):
        week = []
        for i in range(7):
            d = grid_start + timedelta(days=w * 7 + i)
            week.append({
                "date": d,
                "in_month": (d.month == month_start.month),
                "slots": slots_by_date.get(d, []),
            })
        calendar_weeks.append(week)

    # Навигация по месяцам
    prev_month = (month_start - timedelta(days=1)).replace(day=1)
    next_month = (month_start + timedelta(days=32)).replace(day=1)

    can_prev = month_start > current_month_start
    can_next = next_month <= limit_month_start
    is_current_month = (month_start.year == today.year and month_start.month == today.month)

    # === Удаляем полностью «прошедшие» верхние недели (только для текущего месяца) ===
    if is_current_month:
        while calendar_weeks:
            first_week = calendar_weeks[0]
            if all(cell["date"] < today for cell in first_week):
                calendar_weeks.pop(0)
            else:
                break

        # Скрываем дни до сегодняшнего в первой видимой неделе
        if calendar_weeks:
            for cell in calendar_weeks[0]:
                if cell["date"] < today:
                    cell["placeholder"] = True  # будет скрыт в шаблоне через .cell--placeholder

    return render(request, "repairs/slot_select.html", {
        "brand": brand,
        "model": model,
        "repair_type": repair_type,
        "month_start": month_start,
        "prev_month": prev_month,
        "next_month": next_month,
        "weeks": calendar_weeks,
        "today": today,
        "is_current_month": is_current_month,
        "limit_date": limit_date,
        "can_prev": can_prev,
        "can_next": can_next,
        "has_available_slots": bool(all_slots),
    })


def book(request, brand_slug: str, model_slug: str, repair_slug: str):
    """
    Создание брони для выбранного слота (с глобальной проверкой занятости и защитой от гонок)
    + ограничение: запись максимум на MAX_BOOK_AHEAD_DAYS вперёд.

    ДОП: если длительность услуги > 560 мин — онлайн-запись запрещена.
    """
    from django.conf import settings

    MAX_BOOK_AHEAD_DAYS = int(getattr(settings, "REPAIRS_MAX_BOOK_AHEAD_DAYS", 30))

    brand = get_object_or_404(PhoneBrand, slug=brand_slug)
    model = get_object_or_404(PhoneModel, brand=brand, slug=model_slug)
    repair_type = get_object_or_404(RepairType, slug=repair_slug)

    # --- Правило «по согласованию»: блокируем онлайн-бронирование, если длительность > 560
    try:
        price_entry_for_check = ModelRepairPrice.objects.get(
            phone_model=model, repair_type=repair_type, is_active=True
        )
        effective_duration_min = price_entry_for_check.duration_min
    except ModelRepairPrice.DoesNotExist:
        effective_duration_min = repair_type.default_duration_min

    if not effective_duration_min:
        messages.error(request, "Для этой услуги не указана длительность. Запись возможна только по согласованию.")
        return redirect("repairs:repair_list", brand_slug=brand.slug, model_slug=model.slug)

    if effective_duration_min and effective_duration_min > 560:
        messages.error(request, "Онлайн-запись на эту услугу недоступна. Срок по согласованию.")
        return redirect("repairs:repair_list", brand_slug=brand.slug, model_slug=model.slug)

    # слот обязателен
    posted_slot = request.POST.get("slot") if request.method == "POST" else None
    legacy_slot = request.GET.get("slot")
    if posted_slot and legacy_slot and posted_slot.replace(" ", "+") != legacy_slot.replace(" ", "+"):
        messages.error(request, "Некорректный слот времени.")
        return redirect("repairs:slot_select",
                        brand_slug=brand.slug, model_slug=model.slug, repair_slug=repair_type.slug)
    slot_str = posted_slot or legacy_slot
    if not slot_str:
        return redirect("repairs:slot_select",
                        brand_slug=brand.slug, model_slug=model.slug, repair_slug=repair_type.slug)

    # подстраховка: '+' мог превратиться в пробел
    slot_str = slot_str.replace(" ", "+")
    try:
        slot_dt = datetime.fromisoformat(slot_str)
        if slot_dt.tzinfo is None:
            slot_dt = timezone.make_aware(slot_dt)
    except ValueError:
        messages.error(request, "Некорректный слот времени.")
        return redirect("repairs:slot_select",
                        brand_slug=brand.slug, model_slug=model.slug, repair_slug=repair_type.slug)

    # Запрещаем прошлое
    now = timezone.now()
    if slot_dt <= now:
        messages.error(request, "Нельзя записаться на прошедшее время.")
        return redirect("repairs:slot_select",
                        brand_slug=brand.slug, model_slug=model.slug, repair_slug=repair_type.slug)

    # Лимит на дату записи
    limit_date = timezone.localdate() + timedelta(days=MAX_BOOK_AHEAD_DAYS)
    slot_local_date = timezone.localtime(slot_dt).date()
    if slot_local_date > limit_date:
        messages.error(
            request,
            f"Записываться можно максимум на {MAX_BOOK_AHEAD_DAYS} дней вперёд (до {limit_date.strftime('%d.%m.%Y')}).",
        )
        return redirect("repairs:slot_select",
                        brand_slug=brand.slug, model_slug=model.slug, repair_slug=repair_type.slug)

    selection = _build_booking_selection(request, model, repair_type)
    duration_min = selection["total_duration"]
    price = selection["total_price"]

    if (selection["primary_duration"] <= 0
            or any(item.duration_min <= 0 for item in selection["selected_extra_entries"])):
        messages.error(request, "Для выбранных услуг не указана длительность. Запись возможна только по согласованию.")
        return redirect("repairs:slot_select",
                        brand_slug=brand.slug, model_slug=model.slug, repair_slug=repair_type.slug)

    if duration_min > 560:
        messages.error(request, "При добавлении этих услуг онлайн-запись недоступна. Пожалуйста, позвоните нам.")
        return redirect("repairs:slot_select",
                        brand_slug=brand.slug, model_slug=model.slug, repair_slug=repair_type.slug)

    end_dt = slot_dt + timedelta(minutes=duration_min)

    # первичная проверка занятости (глобально по всем активным заявкам)
    if not slot_is_available(
        slot_dt, duration_min, service_duration_minutes=duration_min
    ):
        messages.error(request, "Этот слот уже занят. Пожалуйста, выберите другое время.")
        return redirect("repairs:slot_select",
                        brand_slug=brand.slug, model_slug=model.slug, repair_slug=repair_type.slug)

    is_confirmation = request.method == "POST" and (
        request.POST.get("booking_step") == "confirm"
        or (legacy_slot and "customer_name" in request.POST)
    )
    if is_confirmation:
        form = BookingForm(request.POST)
        if form.is_valid():
            # повторная проверка в транзакции — защита от гонок
            with transaction.atomic():
                lock_day(slot_local_date)
                if slot_dt <= timezone.now() or not slot_is_available(
                    slot_dt, duration_min, service_duration_minutes=duration_min
                ):
                    messages.error(request, "К сожалению, этот слот только что заняли. Выберите другое время.")
                    return redirect("repairs:slot_select",
                                    brand_slug=brand.slug, model_slug=model.slug, repair_slug=repair_type.slug)

                # A repeated confirmation must not reserve a second intake slot.
                if Appointment.objects.filter(
                    phone_model=model,
                    repair_type=repair_type,
                    start=slot_dt,
                    customer_name=form.cleaned_data["customer_name"],
                    customer_phone=form.cleaned_data["customer_phone"],
                    status__in=("new", "confirmed"),
                ).exists():
                    messages.info(request, "Запись на это время уже была отправлена.")
                    return redirect("repairs:slot_select",
                                    brand_slug=brand.slug, model_slug=model.slug, repair_slug=repair_type.slug)

                app = Appointment(
                    source=Appointment.Source.ONLINE,
                    phone_model=model,
                    repair_type=repair_type,
                    start=slot_dt,
                    end=end_dt,
                    customer_name=form.cleaned_data["customer_name"],
                    customer_phone=form.cleaned_data["customer_phone"],
                    account=request.user if request.user.is_authenticated and getattr(getattr(request.user, "account_profile", None), "role", None) == "client" else None,
                    referral_code=form.cleaned_data.get("referral_code", "").strip(),
                    price_original=price,
                )
                # Применяем реф.код и считаем финальную цену
                app.apply_referral(
                    services_count=selection["services_count"],
                    combo_discount_amount=selection["combo_discount"],
                )
                if not app.price_final:
                    app.price_final = app.price_original - app.discount_amount
                app.save()
                AppointmentItem.objects.bulk_create(
                    [
                        AppointmentItem(
                            appointment=app,
                            repair_type=repair_type,
                            price=selection["primary_price"],
                            duration_min=selection["primary_duration"],
                            position=1,
                        )
                    ] + [
                        AppointmentItem(
                            appointment=app,
                            repair_type=item.repair_type,
                            price=item.price,
                            duration_min=item.duration_min,
                            position=index,
                        )
                        for index, item in enumerate(selection["selected_extra_entries"], start=2)
                    ]
                )

            token = _make_booking_success_token(app.id)
            return redirect(f'{redirect("repairs:booking_success", appointment_id=app.id).url}?token={token}')
    else:
        initial = {}
        if request.user.is_authenticated:
            profile = getattr(request.user, "account_profile", None)
            if profile and profile.role == "client":
                initial = {"customer_name": request.user.get_full_name(), "customer_phone": profile.phone}
        form = BookingForm(initial=initial)

    extra_repairs = _get_extra_repairs_for_model(model, repair_type)

    return render(request, "repairs/booking_form.html", {
        "brand": brand,
        "model": model,
        "repair_type": repair_type,
        "selection": selection,
        "slot": slot_dt,
        "duration": duration_min,
        "price": price,
        "selected_repairs": selection["selected_names"],
        "services_count": selection["services_count"],
        "combo_discount": selection["combo_discount"],
        "subtotal": selection["subtotal"],
        "extra_repairs": selection["extra_options"],
        "extra_repair_discount": BOOKING_SUCCESS_EXTRA_REPAIR_DISCOUNT,
        "form": form,
    })


def booking_success(request, appointment_id: int):
    """Страница подтверждения после успешного бронирования."""
    if not _is_valid_booking_success_token(request.GET.get("token"), appointment_id):
        return render(request, "404.html", {"path": request.path}, status=404)
    appointment = get_object_or_404(
        Appointment.objects.select_related("phone_model", "phone_model__brand", "repair_type").prefetch_related("items__repair_type"),
        id=appointment_id,
    )
    selected_slugs = {item.repair_type.slug for item in appointment.items.all()}
    extra_repairs = _get_extra_repairs_for_model(appointment.phone_model, appointment.repair_type, selected_slugs)

    return render(request, "repairs/booking_success.html", {
        "appointment": appointment,
        "extra_repairs": extra_repairs,
        "extra_repair_discount": BOOKING_SUCCESS_EXTRA_REPAIR_DISCOUNT,
    })

# ---------- отчёты по партнёрам ----------

def referral_report_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not (request.user.is_active and request.user.is_staff
                and request.user.has_perm("repairs.view_referralredemption")):
            raise PermissionDenied
        from accounts.access import is_client
        if is_client(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


@referral_report_required
def referrals_report(request):
    """Итоги по всем партнёрам за период (?from=YYYY-MM-DD&to=YYYY-MM-DD&status=...)."""
    today = timezone.localdate()
    month_start = today.replace(day=1)

    date_from = _parse_date_or(month_start, request.GET.get("from"))
    date_to = _parse_date_or(today, request.GET.get("to"))
    status = (request.GET.get("status") or "").strip()

    qs = ReferralRedemption.objects.filter(
        created_at__date__gte=date_from,
        created_at__date__lte=date_to,
    )

    has_status = True
    try:
        ReferralRedemption._meta.get_field("status")
    except FieldDoesNotExist:
        has_status = False

    if has_status and status in {"pending", "accrued", "paid"}:
        qs = qs.filter(status=status)

    annotate_kwargs = {
        "uses": Count("id"),
        "total_discount": Sum("discount_amount"),
        "total_commission": Sum("commission_amount"),
    }
    if has_status:
        annotate_kwargs.update({
            "pending_commission": Sum("commission_amount", filter=Q(status="pending")),
            "accrued_commission": Sum("commission_amount", filter=Q(status="accrued")),
            "paid_commission": Sum("commission_amount", filter=Q(status="paid")),
        })

    rows = (
        qs.values("partner__id", "partner__name", "partner__code")
        .annotate(**annotate_kwargs)
        .order_by("partner__name")
    )

    totals = qs.aggregate(
        total_uses=Count("id"),
        total_discount=Sum("discount_amount"),
        total_commission=Sum("commission_amount"),
    )

    return render(request, "repairs/referrals_report.html", {
        "rows": rows,
        "totals": totals,
        "date_from": date_from,
        "date_to": date_to,
        "status": status if has_status else "",
        "has_status": has_status,
    })

@referral_report_required
def referrals_partner_report(request, code: str):
    """Деталка по одному партнёру (?from=YYYY-MM-DD&to=YYYY-MM-DD&status=...)."""
    partner = get_object_or_404(ReferralPartner, code__iexact=code)

    today = timezone.localdate()
    month_start = today.replace(day=1)

    date_from = _parse_date_or(month_start, request.GET.get("from"))
    date_to = _parse_date_or(today, request.GET.get("to"))
    status = (request.GET.get("status") or "").strip()

    qs = ReferralRedemption.objects.filter(
        partner=partner,
        created_at__date__gte=date_from,
        created_at__date__lte=date_to,
    )

    has_status = True
    try:
        ReferralRedemption._meta.get_field("status")
    except FieldDoesNotExist:
        has_status = False

    if has_status and status in {"pending", "accrued", "paid"}:
        qs = qs.filter(status=status)

    totals = qs.aggregate(
        uses=Count("id"),
        total_discount=Sum("discount_amount"),
        total_commission=Sum("commission_amount"),
    )

    operations = (
        qs.select_related("appointment", "appointment__phone_model", "appointment__repair_type")
        .order_by("-created_at")
    )

    return render(request, "repairs/referrals_partner.html", {
        "partner": partner,
        "operations": operations,
        "totals": totals,
        "date_from": date_from,
        "date_to": date_to,
        "status": status if has_status else "",
        "has_status": has_status,
    })


def contacts(request):
    ctx = {
        "address": "246050, г. Гомель, ул. Гагарина, д. 55, каб. 50",
        "phone": "+375 (44) 568-44-93",
        "work_hours": [
            ("Понедельник", "10:00–18:00"),
            ("Вторник", "10:00–18:00"),
            ("Среда", "10:00–18:00"),
            ("Четверг", "10:00–18:00"),
            ("Пятница", "10:00–18:00"),
            ("Суббота", "10:00–18:00"),
            ("Воскресенье", "выходной"),
        ],
        # ключевые фразы для поиска конкретно сервиса на Гагарина, 55
        "gmaps_query": "ремонт телефонов, Гомель, Гагарина 55",
        "ymaps_query": "ремонт телефонов Гагарина 55 Гомель",
    }
    return render(request, "repairs/contacts.html", ctx)




@csrf_exempt
def yoomoney_webhook(request):
    if request.method == "GET":
        return HttpResponse("YooMoney webhook endpoint", status=200)

    if request.method == "POST":
        # This legacy endpoint intentionally has no business side effects. Never
        # dump payment payloads (which may contain personal data) to stdout.
        logger.info("YooMoney webhook request received")
        return HttpResponse("OK", status=200)

    return HttpResponse("Method not allowed", status=405)
