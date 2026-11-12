from django.db import models


class ProbeLog(models.Model):
    """
    Diagnostic only - captures what Chord sends on an MCP tool call so we
    can tell whether any value (headers or metadata) stays stable within
    one conversation and differs across conversations. Delete this model
    once the real identity mechanism is confirmed one way or the other.
    """
    created_at = models.DateTimeField(auto_now_add=True)
    headers = models.JSONField(default=dict)
    meta = models.JSONField(default=dict)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"ProbeLog #{self.pk} @ {self.created_at:%Y-%m-%d %H:%M:%S}"
