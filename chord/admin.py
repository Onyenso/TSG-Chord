from django.contrib import admin

from chord.models import ProbeLog


@admin.register(ProbeLog)
class ProbeLogAdmin(admin.ModelAdmin):
    """
    Read-only view of the identity probe's records. Adding and editing are
    switched off because the rows are evidence of what Chord actually sent;
    they should only ever be written by the probe.
    """
    list_display = ("id", "created_at", "note")
    readonly_fields = ("created_at", "headers", "meta", "note")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
