import secrets
from datetime import timedelta

from django.db import models
from django.utils import timezone

WATCH_DURATION_DAYS = 30
WATCH_CODE_CHARACTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
WATCH_CODE_LENGTH = 8


def default_watch_expiry():
    """
    Expiry for a new watch: WATCH_DURATION_DAYS from now. Watches expire so
    that a request someone made and forgot about doesn't keep emailing them
    forever. This is a function rather than a value because a default
    computed once at import time would give every watch the same expiry.
    """
    return timezone.now() + timedelta(days=WATCH_DURATION_DAYS)


def generate_watch_code() -> str:
    """
    Returns a random code like 'K7MQ2XPA'. With 31 possible characters in 8
    positions there are 31^8, about 852 billion, possible codes, far too
    many to guess.

    Chord passes no customer identity to MCP tools (see chord/mcp_probe.py),
    so this code plus the customer's email is what proves a watch is theirs.
    That is why it uses the `secrets` module, which is meant for values that
    must be unpredictable, instead of `random`, whose output can be
    predicted from earlier values.
    """
    return "".join(secrets.choice(WATCH_CODE_CHARACTERS) for _ in range(WATCH_CODE_LENGTH))


class Category(models.TextChoices):
    PHONE = "phone", "Phone"
    LAPTOP = "laptop", "Laptop"


class StockItem(models.Model):
    """
    A device Slot has (or had) in stock. The data is invented for the demo
    and managed in Django admin. Every save (a new item, a price change, a
    restock) triggers watch matching through the post_save signal in
    watches/signals.py.

    `category` is required (no blank) because every real device is either a
    phone or a laptop. An item without one would slip past any search or
    watch that asked for a specific kind.
    """
    category = models.CharField(max_length=10, choices=Category.choices)
    brand = models.CharField(max_length=50)
    model_name = models.CharField(max_length=120)
    cpu = models.CharField(max_length=120, blank=True)
    ram_gb = models.PositiveSmallIntegerField()
    storage_gb = models.PositiveIntegerField()
    price = models.DecimalField(max_digits=12, decimal_places=2, help_text="Price in naira.")
    quantity = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True, help_text="Untick to hide from search and matching.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["brand", "model_name"]

    def __str__(self):
        return f"{self.brand} {self.model_name}"

    @property
    def in_stock(self) -> bool:
        return self.is_active and self.quantity > 0

    def specs_display(self) -> str:
        """
        One-line spec summary used in chat replies and alert emails. The
        category is left out of it on purpose: describe_item in
        watches/services.py returns the category as its own field for chat,
        and the alert email shows it next to the device name, so adding it
        here would print it twice.
        """
        parts = [self.cpu] if self.cpu else []
        parts += [f"{self.ram_gb}GB RAM", f"{self.storage_gb}GB storage"]
        return ", ".join(parts)


class WatchQuerySet(models.QuerySet):
    def active(self):
        """Watches still eligible for alerts: status active and not past expiry."""
        return self.filter(status=Watch.Status.ACTIVE, expires_at__gt=timezone.now())


class Watch(models.Model):
    """
    A customer's request to be emailed when a device matching their criteria
    is in stock at or below `max_price`. A blank category or brand, or an
    empty minimum, means "any". So a watch with no category matches phones
    and laptops alike, which is what a customer who says "any device under
    ₦300k" wants. There is no customer account: the email address is where
    alerts go, and the code plus that email is how the customer proves the
    watch is theirs in chat.
    """
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"

    code = models.CharField(max_length=WATCH_CODE_LENGTH, unique=True, editable=False)
    email = models.EmailField()
    category = models.CharField(max_length=10, choices=Category.choices, blank=True)
    brand = models.CharField(max_length=50, blank=True)
    min_ram_gb = models.PositiveSmallIntegerField(null=True, blank=True)
    min_storage_gb = models.PositiveIntegerField(null=True, blank=True)
    max_price = models.DecimalField(max_digits=12, decimal_places=2, help_text="Price in naira.")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    expires_at = models.DateTimeField(default=default_watch_expiry)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = WatchQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        # Matching and the worker both look for watches by status and expiry
        # (active and not yet expired), so this index serves both queries.
        indexes = [models.Index(fields=["status", "expires_at"])]

    def __str__(self):
        return f"{self.code} ({self.email})"

    def save(self, *args, **kwargs):
        """
        Gives the watch a code on its first save. If the random code already
        belongs to another watch (very unlikely) it picks another. The unique
        constraint on `code` is the final guard if two saves ever picked the
        same new code at the same moment.
        """
        if not self.code:
            code = generate_watch_code()
            while Watch.objects.filter(code=code).exists():
                code = generate_watch_code()
            self.code = code
        super().save(*args, **kwargs)

    def criteria_display(self) -> str:
        """
        Plain-English summary, e.g. 'Laptop, Lenovo, 16GB+ RAM, any storage,
        up to ₦650,000'. The category comes first because it is the first
        thing a customer says ("I want a laptop..."). get_category_display()
        gives the label ("Laptop") rather than the stored value ("laptop").
        """
        parts = [
            self.get_category_display() if self.category else "any device",
            self.brand or "any brand",
            f"{self.min_ram_gb}GB+ RAM" if self.min_ram_gb else "any RAM",
            f"{self.min_storage_gb}GB+ storage" if self.min_storage_gb else "any storage",
            f"up to ₦{self.max_price:,.0f}",
        ]
        return ", ".join(parts)


class Alert(models.Model):
    """
    One email telling a watch's owner about one stock item.

    There is at most one Alert per (watch, stock_item), enforced by the
    unique constraint below. Admin saves the same item many times (price
    edits, restocks), and each save re-runs matching. The constraint makes
    sure the customer is emailed about a given device only once, however
    often it is saved.

    Status lifecycle: PENDING while a send is in progress, SENT once the
    email provider accepts the message (recorded by the dispatcher's
    on_result callback, along with the provider's message id), FAILED when
    every attempt failed. The run_watch_worker command retries FAILED
    alerts, and also PENDING ones that have been stuck long enough that
    their sending thread must have died.

    `updated_at` matters for that last case: the worker reads it to tell a
    send in progress from a stuck one, so every status change has to set it.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"

    watch = models.ForeignKey(Watch, on_delete=models.CASCADE, related_name="alerts")
    stock_item = models.ForeignKey(StockItem, on_delete=models.CASCADE, related_name="alerts")
    price_at_match = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    provider_message_id = models.CharField(max_length=255, blank=True)
    last_error = models.TextField(blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["watch", "stock_item"], name="unique_alert_per_watch_item"),
        ]

    def __str__(self):
        return f"{self.watch.code} → {self.stock_item} ({self.status})"
