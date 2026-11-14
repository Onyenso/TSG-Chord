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
    Read-only record of every alert email: its status, how many attempts it
    took, and the provider's message id when it was sent. Adding and
    editing are switched off because these rows are written only by the
    matching code and the worker, and the worker decides what to retry from
    them; a manual edit could cause a resend or hide a failure.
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

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
