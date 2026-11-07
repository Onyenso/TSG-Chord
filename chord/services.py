"""
chord/services.py

Thin client for the Chord HTTP API (api.chordhq.xyz).

Design intent: this is reusable from the main app (per-watch delivery,
one conversation_id per customer) AND from the test_chord_delivery probe
(one hardcoded test conversation_id). It has NO notion of "the"
customer or "the" conversation — conversation_id is always supplied by
the caller.

workspace_id / teammate_id / api key / base URL are read from Django
settings (loaded from env in config.settings.base) because they're
static per deployment (one workspace, one teammate, regardless of how
many customers). conversation_id is NOT — that varies per customer and
must come from the caller (a Watch's customer record in the main app,
or the probe's single test destination).

NOTE: scheduled-task field names below (task_type, payload.platform,
payload.conversation_id, payload.body) are per the Chord docs reviewed
so far and have NOT been exercised against a live workspace yet
(no credentials). Treat the exact payload shape as provisional until
the first --send run against the simulator confirms it.
"""
import time
from datetime import datetime, timedelta, timezone

import requests
from django.conf import settings

TERMINAL_TASK_STATUSES = {"COMPLETED", "FAILED", "CANCELLED"}


class ChordAPIError(Exception):
    """Raised for any non-2xx response from the Chord API."""


class ChordClient:
    """
    Minimal client for the parts of the Chord API this project uses:
    creating one-off scheduled MESSAGE tasks and polling their status.

    Credentials and workspace ids come from Django settings on each call
    (CHORD_API_KEY, CHORD_API_BASE_URL, CHORD_WORKSPACE_ID,
    CHORD_TEAMMATE_ID). Call as ChordClient.method(...).
    """

    @staticmethod
    def _headers():
        """Auth headers for a Chord request. Reads CHORD_API_KEY from settings."""
        return {
            "Authorization": f"Bearer {settings.CHORD_API_KEY}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def create_whatsapp_message_task(conversation_id, body, lead_seconds=60, scheduled_at=None):
        """
        Schedule a one-off WhatsApp MESSAGE task delivering `body` into
        `conversation_id`.

        conversation_id is always caller-supplied: the main app passes
        the conversation_id tied to a specific customer's Watch; the
        probe passes its single fixed test conversation id. This method
        never reads a conversation id from settings.

        Chord requires scheduled_at to be in the future, so this
        defaults to `lead_seconds` from now (60s) rather than run-now,
        to avoid calling /scheduled-tasks/{id}/run, which in turn avoids
        the double-send risk.

        Returns the created task dict (includes its id).
        Raises ChordAPIError on a non-2xx response.
        """
        if scheduled_at is None:
            scheduled_at = datetime.now(timezone.utc) + timedelta(seconds=lead_seconds)

        payload = {
            "workspace_id": settings.CHORD_WORKSPACE_ID,
            "teammate_id": settings.CHORD_TEAMMATE_ID,
            "task_type": "MESSAGE",
            "scheduled_at": scheduled_at.isoformat(),
            "payload": {
                "platform": "WHATSAPP",
                "conversation_id": conversation_id,
                "body": body,
            },
        }
        response = requests.post(
            f"{settings.CHORD_API_BASE_URL}/v1/scheduled-tasks",
            json=payload,
            headers=ChordClient._headers(),
            timeout=10,
        )
        if not response.ok:
            raise ChordAPIError(
                f"Chord scheduled-task creation failed ({response.status_code}): {response.text}"
            )
        return response.json()

    @staticmethod
    def get_task_status(task_id):
        """
        Fetch one scheduled task by id.
        Returns the task dict.
        Raises ChordAPIError on a non-2xx response.
        """
        response = requests.get(
            f"{settings.CHORD_API_BASE_URL}/v1/scheduled-tasks/{task_id}",
            headers=ChordClient._headers(),
            timeout=10,
        )
        if not response.ok:
            raise ChordAPIError(
                f"Chord task status fetch failed ({response.status_code}): {response.text}"
            )
        return response.json()

    @staticmethod
    def poll_task_status(task_id, timeout_seconds=90, interval_seconds=5):
        """
        Poll get_task_status until a terminal status or timeout.

        Returns (status, task_dict). status is "undetermined" on
        timeout — callers must NOT treat a timeout as license to retry
        or re-send; that decision belongs to the caller (the probe
        command explicitly refuses to).
        """
        deadline = time.monotonic() + timeout_seconds
        last_task = None

        while time.monotonic() < deadline:
            last_task = ChordClient.get_task_status(task_id)
            if last_task.get("status") in TERMINAL_TASK_STATUSES:
                return last_task["status"], last_task
            time.sleep(interval_seconds)
        return "undetermined", last_task
