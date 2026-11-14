from django.contrib import admin

from watches.models import Alert, StockItem, Watch


@admin.register(StockItem)
class StockItemAdmin(admin.ModelAdmin):
    """
    Where demo stock is added and repriced. Every save here runs watch
    matching (see watches/signals.py), so this is how alert emails are
    triggered in the demo.
    """
    list_display = (
        "__str__",
        "category",
        "cpu",
        "ram_gb",
        "storage_gb",
        "price",
        "quantity",
        "is_active",
        "updated_at",
    )
    # Category is a filter, not a search field: it only has two values, so
    # a sidebar link is quicker than typing.
    list_filter = ("category", "brand", "is_active")
    search_fields = ("brand", "model_name", "cpu")


@admin.register(Watch)
class WatchAdmin(admin.ModelAdmin):
    """
    Watches as customers created them through the chat. The code is
    read-only because it is generated once and has already been given to
    the customer; changing it here would lock them out of their watch.
    """
    list_display = (
        "code",
        "email",
        "category",
        "brand",
        "min_ram_gb",
        "min_storage_gb",
        "max_price",
        "status",
        "expires_at",
        "created_at",
    )
    list_filter = ("status", "category", "brand")
    search_fields = ("code", "email")
    readonly_fields = ("code", "created_at", "cancelled_at")


@admin.register(Alert)
class AlertAdmin(admin.ModelAdmin):
    """
    One row per alert email. Adding is switched off because matching creates
    these rows. Editing is allowed so a stuck alert can be corrected here.
    Setting status back to failed makes the worker retry it on its next pass.

    created_at and updated_at stay read-only. The worker reads updated_at to
    tell a send in progress from a stuck one, and that field moves on its
    own whenever the row is saved.
    """
    list_display = (
        "watch",
        "stock_item",
        "price_at_match",
        "status",
        "attempts",
        "sent_at",
        "created_at",
    )
    list_filter = ("status",)
    search_fields = ("watch__code", "watch__email", "provider_message_id")
    readonly_fields = ("created_at", "updated_at")

    def has_add_permission(self, request):
        """Matching creates alerts. A row added by hand would skip that path."""
        return False
