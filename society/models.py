import re
from decimal import Decimal

from django.db import models

from sales.uploads import logo_path, validate_photo
from .scope import ScopedManager, current_society_id


class Society(models.Model):
    name = models.CharField(max_length=150)
    address = models.CharField(max_length=255, blank=True)
    registration_no = models.CharField(max_length=60, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    rules = models.TextField(blank=True, help_text="Rules and regulations")
    logo = models.ImageField("Logo (printed on the sales contract)", upload_to=logo_path, blank=True,
                             validators=[validate_photo])

    class Meta:
        verbose_name_plural = "societies"

    def __str__(self):
        return self.name


class SocietyOwned(models.Model):
    """Abstract base for records that belong to one society directly (members, leads, staff, vouchers ...)."""

    society = models.ForeignKey("society.Society", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="+", editable=False)

    objects = ScopedManager("society")

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.society_id is None:
            self.society_id = current_society_id() or Society.objects.order_by("pk").values_list("pk", flat=True).first()
        super().save(*args, **kwargs)


class Phase(models.Model):
    society = models.ForeignKey(Society, on_delete=models.CASCADE, related_name="phases")
    name = models.CharField(max_length=60)

    objects = ScopedManager("society")

    class Meta:
        ordering = ["society", "name"]
        unique_together = ("society", "name")

    def __str__(self):
        return f"{self.name}"


class Block(models.Model):
    phase = models.ForeignKey(Phase, on_delete=models.CASCADE, related_name="blocks")
    name = models.CharField(max_length=60)
    sector = models.CharField(max_length=60, blank=True)

    objects = ScopedManager("phase__society")

    class Meta:
        ordering = ["phase", "name"]
        unique_together = ("phase", "name")

    def __str__(self):
        return f"{self.phase.name} ({self.name})"


class Plot(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        BOOKED = "booked", "Booked"
        SOLD = "sold", "Sold"
        RESERVED = "reserved", "Reserved"

    class Category(models.TextChoices):
        RESIDENTIAL = "residential", "Residential"
        COMMERCIAL = "commercial", "Commercial"

    class Development(models.TextChoices):
        DEVELOPED = "developed", "Developed"
        UNDER_DEVELOPMENT = "under_development", "Under development"

    class Possession(models.TextChoices):
        NOT_POSSESSED = "not_possessed", "Not handed over"
        POSSESSED = "possessed", "Possession given"

    block = models.ForeignKey(Block, on_delete=models.PROTECT, related_name="plots")
    plot_number = models.CharField(max_length=20, help_text="e.g. A-101")
    size_marla = models.DecimalField(max_digits=6, decimal_places=2, help_text="Size in Marla (1 Kanal = 20 Marla)")
    dimensions = models.CharField(max_length=40, blank=True, help_text="Width x length in feet, e.g. 15 x 45")
    category = models.CharField(max_length=12, choices=Category.choices, default=Category.RESIDENTIAL)
    price = models.BigIntegerField(help_text="Price in PKR")
    cost_price = models.BigIntegerField("Cost price", default=0,
                                        help_text="What the society paid for this plot (land + development), in PKR. Visible only to admin and accountant.")
    location = models.CharField(max_length=150, blank=True, help_text="e.g. Corner, Main boulevard")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.AVAILABLE)
    development_status = models.CharField(max_length=20, choices=Development.choices, default=Development.UNDER_DEVELOPMENT)
    possession_status = models.CharField(max_length=15, choices=Possession.choices, default=Possession.NOT_POSSESSED)
    # Temporary until the Customer model arrives on Day 2 (becomes a ForeignKey then).
    owner_name = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ScopedManager("block__phase__society")

    class Meta:
        ordering = ["block", "plot_number"]
        unique_together = ("block", "plot_number")

    def __str__(self):
        return f"{self.plot_number} ({self.size_label})"

    @property
    def margin(self) -> int:
        """List price minus cost price."""
        return self.price - self.cost_price

    @property
    def margin_percent(self):
        return round(self.margin * 100 / self.price) if self.price and self.cost_price else None

    @property
    def area_sqft(self):
        """Square feet worked out from dimensions such as '15 x 45' or 15'4" x 45'. None if unclear."""
        sides = re.split(r"\s*[xX×]\s*", self.dimensions.strip())
        if len(sides) != 2:
            return None
        feet = []
        for side in sides:
            match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*'?(?:\s*-?\s*(\d+)\s*\")?", side)
            if not match:
                return None
            feet.append(float(match[1]) + int(match[2] or 0) / 12)
        return round(feet[0] * feet[1])

    @property
    def size_label(self) -> str:
        size = Decimal(self.size_marla)
        if size % 20 == 0:
            kanal = int(size // 20)
            return f"{kanal} Kanal"
        return f"{size.normalize():f} Marla"
