from django.db import models


class ProbeLog(models.Model):
    """
    One call to the identity probe tool in chord/mcp_probe.py: the request
    headers and MCP metadata Chord sent with it. We used these rows to see
    whether any value stayed the same within one conversation and changed
    between conversations, which would have let us identify the customer.
    None did, so the tools identify a watch by its code plus email instead.

    The probe is no longer mounted, so nothing writes to this table now. The
    model is kept so the recorded rows stay available as evidence for the
    field notes (docs/field-notes.md).
    """
    created_at = models.DateTimeField(auto_now_add=True)
    headers = models.JSONField(default=dict)
    meta = models.JSONField(default=dict)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"ProbeLog #{self.pk} @ {self.created_at:%Y-%m-%d %H:%M:%S}"
