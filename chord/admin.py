from django.contrib import admin

from chord.models import ProbeLog


@admin.register(ProbeLog)
class ProbeLogAdmin(admin.ModelAdmin):
    list_display = ("id", "created_at", "note")
    readonly_fields = ("created_at", "headers", "meta", "note")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
