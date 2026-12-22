"""База данных приложения repairs.

Сущности: бренды и модели телефонов, типы ремонта и цены,
мастера, рабочие часы и записи на ремонт.

Реферальная система: модели ``ReferralPartner`` и ``ReferralRedemption``.
Партнёры (продавцы) выдают клиентам коды на скидку; клиент получает
скидку, продавец — комиссию после завершения ремонта.
"""
from __future__ import annotations

from decimal import Decimal
from datetime import timedelta

from django.db import models
from django.conf import settings
from django.utils import timezone

from core.image_utils import convert_field_image_to_webp


class PhoneBrand(models.Model):
    organization = models.ForeignKey("tenancy.Organization", on_delete=models.PROTECT, null=True, blank=True)
    name = models.CharField("Название бренда", max_length=50, unique=True)
    slug = models.SlugField("Слаг", unique=True)
    logo = models.ImageField("Логотип", upload_to="brands/", blank=True, null=True)  # ← NEW

    class Meta:
        verbose_name = "Бренд"
        verbose_name_plural = "Бренды"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs) -> None:
        convert_field_image_to_webp(self, "logo")
        super().save(*args, **kwargs)


class PhoneModel(models.Model):
    CATEGORY_CHOICES = [
        ("phone", "Телефон"),
        ("tablet", "Планшет"),
        ("watch", "Смарт-часы"),
    ]

    brand = models.ForeignKey(
        PhoneBrand,
        verbose_name="Бренд",
        on_delete=models.CASCADE,
        related_name="models",
    )
    name = models.CharField("Модель", max_length=80)
    slug = models.SlugField("Слаг", unique=True)
    image = models.ImageField("Фото модели", upload_to="models/", blank=True, null=True)
    category = models.CharField(
        "Категория",
        max_length=10,
        choices=CATEGORY_CHOICES,
        default="phone",
        db_index=True,
    )

    class Meta:
        verbose_name = "Модель устройства"
        verbose_name_plural = "Модели устройств"
        ordering = ["brand__name", "category", "name"]
        unique_together = ["brand", "name"]

    def __str__(self) -> str:
        return f"{self.brand.name} {self.name}"

    def save(self, *args, **kwargs) -> None:
        convert_field_image_to_webp(self, "image")
        super().save(*args, **kwargs)


class RepairType(models.Model):
    organization = models.ForeignKey("tenancy.Organization", on_delete=models.PROTECT, null=True, blank=True)
    name = models.CharField("Тип ремонта", max_length=80)
    slug = models.SlugField("Слаг", unique=True)
    default_duration_min = models.PositiveIntegerField("Длительность по умолчанию (мин)", default=60)

    class Meta:
        verbose_name = "Тип ремонта"
        verbose_name_plural = "Типы ремонта"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class ModelRepairPrice(models.Model):
    phone_model = models.ForeignKey(
        PhoneModel,
        verbose_name="Модель",
        on_delete=models.CASCADE,
        related_name="prices",
    )
    repair_type = models.ForeignKey(
        RepairType,
        verbose_name="Тип ремонта",
        on_delete=models.CASCADE,
        related_name="model_prices",
    )
    price = models.DecimalField("Цена (BYN)", max_digits=10, decimal_places=2)

    duration_min = models.PositiveIntegerField("Длительность (мин)")
    is_active = models.BooleanField("Активна", default=True)

    class Meta:
        verbose_name = "Цена ремонта по модели"
        verbose_name_plural = "Цены ремонтов по моделям"
        ordering = ["phone_model__brand__name", "phone_model__name", "repair_type__name"]
        unique_together = ["phone_model", "repair_type"]

    def __str__(self) -> str:
        return f"{self.phone_model} — {self.repair_type} ({self.price} BYN)"


class ReferralPartner(models.Model):
    organization = models.ForeignKey("tenancy.Organization", on_delete=models.PROTECT, null=True, blank=True)
    name = models.CharField("Партнёр (продавец)", max_length=120)
    contact = models.CharField("Контакты", max_length=120, blank=True)
    code = models.CharField("Код", max_length=16, unique=True)
    client_discount_pct = models.DecimalField("Скидка клиенту (%)", max_digits=4, decimal_places=2, default=Decimal("5.00"))
    partner_commission_pct = models.DecimalField("Комиссия партнёру (%)", max_digits=4, decimal_places=2, default=Decimal("5.00"))
    expires_at = models.DateTimeField("Действует до", null=True, blank=True)
    max_uses = models.PositiveIntegerField("Макс. использований", null=True, blank=True)

    class Meta:
        verbose_name = "Партнёр (продавец)"
        verbose_name_plural = "Партнёры (продавцы)"
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.code})"

    def is_active(self) -> bool:
        if self.code.startswith("PEND"):
            return False
        if self.expires_at and self.expires_at < timezone.now():
            return False
        if self.max_uses is not None and self.redemptions.count() >= self.max_uses:
            return False
        return True


class ReferralRedemption(models.Model):
    STATUS_CHOICES = [
        ("pending", "Ожидает выполнения"),
        ("accrued", "Начислено (запись выполнена)"),
        ("paid", "Выплачено партнёру"),
        ("cancelled", "Отменено"),
    ]

    partner = models.ForeignKey(
        ReferralPartner,
        verbose_name="Партнёр",
        on_delete=models.PROTECT,
        related_name="redemptions",
    )
    phone = models.CharField("Телефон клиента", max_length=20)
    appointment = models.ForeignKey(
        "Appointment",
        verbose_name="Запись",
        on_delete=models.CASCADE,
        related_name="referrals",
    )
    discount_amount = models.DecimalField("Сумма скидки", max_digits=10, decimal_places=2)
    commission_amount = models.DecimalField("Комиссия партнёра", max_digits=10, decimal_places=2)
    status = models.CharField("Статус выплаты", max_length=10, choices=STATUS_CHOICES, default="pending", db_index=True)
    paid_at = models.DateTimeField("Дата выплаты", null=True, blank=True)
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        verbose_name = "Использование реф-кода"
        verbose_name_plural = "Использования реф-кодов"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["partner", "appointment"], name="uniq_partner_appointment_redemption"),
        ]

    def __str__(self) -> str:
        return f"{self.partner.code} → #{self.appointment_id} [{self.get_status_display()}]"


class Technician(models.Model):
    organization = models.ForeignKey("tenancy.Organization", on_delete=models.PROTECT, null=True, blank=True)
    name = models.CharField("Имя мастера", max_length=80)
    skills = models.ManyToManyField(RepairType, verbose_name="Навыки", related_name="technicians")

    class Meta:
        verbose_name = "Мастер"
        verbose_name_plural = "Мастера"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class WorkingHour(models.Model):
    organization = models.ForeignKey("tenancy.Organization", on_delete=models.PROTECT, null=True, blank=True)
    WEEKDAYS = [
        (0, "Понедельник"),
        (1, "Вторник"),
        (2, "Среда"),
        (3, "Четверг"),
        (4, "Пятница"),
        (5, "Суббота"),
        (6, "Воскресенье"),
    ]
    weekday = models.IntegerField("День недели", choices=WEEKDAYS)
    start = models.TimeField("Начало")
    end = models.TimeField("Конец")

    class Meta:
        verbose_name = "Часы работы"
        verbose_name_plural = "Часы работы"
        ordering = ["weekday", "start"]

    def __str__(self) -> str:
        return f"{self.get_weekday_display()}: {self.start}–{self.end}"


class TimeOff(models.Model):
    technician = models.ForeignKey(
        Technician,
        verbose_name="Мастер",
        on_delete=models.CASCADE,
        related_name="time_off",
    )
    start = models.DateTimeField("С")
    end = models.DateTimeField("По")
    reason = models.CharField("Причина", max_length=120, blank=True)

    class Meta:
        verbose_name = "Отсутствие мастера"
        verbose_name_plural = "Отсутствия мастеров"
        ordering = ["start"]

    def __str__(self) -> str:
        return f"{self.technician} вне графика {self.start}–{self.end} ({self.reason})"


class OnlineBookingSettings(models.Model):
    """Database override of the existing REPAIRS_MAX_PARALLEL_APPOINTMENTS setting."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    repairs_max_parallel_appointments = models.PositiveSmallIntegerField(null=True, blank=True)
    include_internal = models.BooleanField(default=False)


class Appointment(models.Model):
    class Source(models.TextChoices):
        ONLINE = "ONLINE", "Публичный сайт"
        MANUAL = "MANUAL", "Сотрудник мастерской"
    source = models.CharField(max_length=6, choices=Source.choices, default=Source.MANUAL, db_index=True)

    organization = models.ForeignKey("tenancy.Organization", on_delete=models.PROTECT, null=True, blank=True)
    COMBO_DISCOUNT_PER_EXTRA_REPAIR = Decimal("30.00")
    STATUS_CHOICES = [
        ("new", "Новая"),
        ("confirmed", "Подтверждена"),
        ("done", "Завершена"),
        ("cancelled", "Отмена"),
        ("no_show", "Не пришёл"),
    ]

    phone_model = models.ForeignKey(
        PhoneModel,
        verbose_name="Модель",
        on_delete=models.PROTECT,
        related_name="appointments",
    )
    repair_type = models.ForeignKey(
        RepairType,
        verbose_name="Тип ремонта",
        on_delete=models.PROTECT,
        related_name="appointments",
    )
    technician = models.ForeignKey(
        Technician,
        verbose_name="Мастер",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="appointments",
    )
    start = models.DateTimeField("Начало")
    end = models.DateTimeField("Окончание")
    customer_name = models.CharField("Имя клиента", max_length=120)
    customer_phone = models.CharField("Телефон клиента", max_length=20)
    referral_code = models.CharField("Код продавца", max_length=16, blank=True)
    price_original = models.DecimalField("Цена до скидки", max_digits=10, decimal_places=2)
    combo_discount_amount = models.DecimalField(
        "Скидка за несколько ремонтов",
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    discount_amount = models.DecimalField("Скидка", max_digits=10, decimal_places=2, default=Decimal("0.00"))
    price_final = models.DecimalField("Итоговая цена", max_digits=10, decimal_places=2)
    status = models.CharField("Статус", max_length=12, choices=STATUS_CHOICES, default="new")
    account = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="Аккаунт клиента", on_delete=models.SET_NULL,
        related_name="repair_appointments", null=True, blank=True,
    )
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        verbose_name = "Запись"
        verbose_name_plural = "Записи"
        ordering = ["-start"]
        indexes = [models.Index(fields=["status", "start"])]

    def __str__(self) -> str:
        return f"{self.customer_name} • {self.phone_model} • {self.repair_type} • {self.start:%d.%m.%Y %H:%M}"

    @property
    def workload_minutes(self):
        total = self.items.aggregate(total=models.Sum("duration_min"))["total"]
        if total is not None:
            return int(total)
        return int((self.end - self.start).total_seconds() // 60)

    @property
    def duration(self) -> timedelta:
        return self.end - self.start

    @classmethod
    def combo_discount_for_count(cls, services_count: int) -> Decimal:
        extra_repairs = max(int(services_count or 0) - 1, 0)
        return (cls.COMBO_DISCOUNT_PER_EXTRA_REPAIR * extra_repairs).quantize(Decimal("0.01"))

    @property
    def services_count(self) -> int:
        if not self.pk:
            return 1
        prefetched = getattr(self, "_prefetched_objects_cache", {}).get("items")
        if prefetched is not None:
            return max(len(prefetched), 1)
        return self.items.count() or 1

    @property
    def services_display(self) -> str:
        if not self.pk:
            return self.repair_type.name
        prefetched = getattr(self, "_prefetched_objects_cache", {}).get("items")
        if prefetched is not None:
            names = [item.repair_type.name for item in prefetched]
        else:
            names = list(
                self.items.select_related("repair_type")
                .order_by("position", "id")
                .values_list("repair_type__name", flat=True)
            )
        if not names:
            return self.repair_type.name
        return ", ".join(names)

    def apply_referral(
        self,
        services_count: int | None = None,
        combo_discount_amount: Decimal | None = None,
    ) -> None:
        base_price = Decimal(self.price_original or 0).quantize(Decimal("0.01"))
        if combo_discount_amount is None:
            combo_discount = min(
                self.combo_discount_for_count(services_count or self.services_count),
                base_price,
            )
        else:
            combo_discount = min(Decimal(combo_discount_amount), base_price).quantize(Decimal("0.01"))
        self.combo_discount_amount = combo_discount
        subtotal = (base_price - combo_discount).quantize(Decimal("0.01"))

        if not self.referral_code:
            self.discount_amount = combo_discount
            self.price_final = subtotal
            return
        try:
            partner = ReferralPartner.objects.get(code__iexact=self.referral_code)
        except ReferralPartner.DoesNotExist:
            self.discount_amount = combo_discount
            self.price_final = subtotal
            return

        if not partner.is_active():
            self.discount_amount = combo_discount
            self.price_final = subtotal
            return

        referral_discount = (subtotal * partner.client_discount_pct / Decimal("100")).quantize(Decimal("0.01"))
        self.discount_amount = (combo_discount + referral_discount).quantize(Decimal("0.01"))
        self.price_final = (base_price - self.discount_amount).quantize(Decimal("0.01"))

    def save(self, *args, **kwargs) -> None:
        if not self.price_final:
            self.price_final = self.price_original - self.discount_amount
        super().save(*args, **kwargs)


class AppointmentItem(models.Model):
    appointment = models.ForeignKey(
        Appointment,
        verbose_name="Запись",
        on_delete=models.CASCADE,
        related_name="items",
    )
    repair_type = models.ForeignKey(
        RepairType,
        verbose_name="Тип ремонта",
        on_delete=models.PROTECT,
        related_name="appointment_items",
    )
    price = models.DecimalField("Цена (BYN)", max_digits=10, decimal_places=2)
    duration_min = models.PositiveIntegerField("Длительность (мин)")
    position = models.PositiveSmallIntegerField("Порядок", default=0)

    class Meta:
        verbose_name = "Услуга в заявке"
        verbose_name_plural = "Услуги в заявке"
        ordering = ["position", "id"]

    def __str__(self) -> str:
        return f"{self.appointment_id} • {self.repair_type.name}"


class WorkshopDayCapacity(models.Model):
    organization = models.ForeignKey("tenancy.Organization", on_delete=models.PROTECT, null=True, blank=True)
    date = models.DateField("Дата", unique=True)
    capacity_minutes = models.PositiveIntegerField("Мощность, минут", default=720)
    reserve_minutes = models.PositiveIntegerField("Резерв, минут", default=120)
    manual_adjustment_minutes = models.IntegerField("Корректировка, минут", default=0)
    is_closed = models.BooleanField("День закрыт", default=False)
    note = models.CharField("Комментарий", max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Мощность рабочего дня"
        verbose_name_plural = "Мощность рабочих дней"
        ordering = ["-date"]

    @property
    def effective_capacity(self):
        return max(0, self.capacity_minutes - self.reserve_minutes + self.manual_adjustment_minutes)

    def __str__(self):
        return f"{self.date:%d.%m.%Y}: {self.effective_capacity} мин"


class BookingBlock(models.Model):
    organization = models.ForeignKey("tenancy.Organization", on_delete=models.PROTECT, null=True, blank=True)
    date = models.DateField("Дата", db_index=True)
    start_time = models.TimeField("Начало")
    end_time = models.TimeField("Окончание")
    reason = models.CharField("Причина", max_length=160, blank=True)
    is_active = models.BooleanField("Активна", default=True)

    class Meta:
        verbose_name = "Блокировка онлайн-записи"
        verbose_name_plural = "Блокировки онлайн-записи"
        ordering = ["-date", "start_time"]
        indexes = [models.Index(fields=["date", "is_active"])]

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.end_time <= self.start_time:
            raise ValidationError({"end_time": "Окончание должно быть позже начала."})

    def __str__(self):
        return f"{self.date:%d.%m.%Y} {self.start_time:%H:%M}–{self.end_time:%H:%M}"



class PageView(models.Model):
    organization = models.ForeignKey("tenancy.Organization", on_delete=models.PROTECT, null=True, blank=True)
    path = models.CharField(max_length=255, db_index=True)
    user_agent = models.TextField(blank=True)
    ip_address = models.GenericIPAddressField(blank=True, null=True)
    referer = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.path} ({self.created_at:%Y-%m-%d %H:%M})"


class AnalyticsLink(PageView):
    """Dormant proxy retained to match migration 0008; never registered in admin.

    PageView storage is intentionally preserved until its separately approved
    removal. No visit collection or reporting uses either model.
    """

    class Meta:
        proxy = True
        verbose_name = "Аналитика"
        verbose_name_plural = "Аналитика"
