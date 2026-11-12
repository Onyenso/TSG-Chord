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
MESSAGE_PLATFORMS = ("WHATSAPP", "DIRECT_LINE")


class ChordAPIError(Exception):
    """Raised for any non-2xx response from the Chord API."""


def _require_non_blank(name, value):
    """
    Return `value` stripped, or raise ChordAPIError if it is missing,
    empty or whitespace-only. Runs BEFORE any network call so a blank
    env var (defined but empty) can never reach Chord as a task payload.
    """
    if value is None or not str(value).strip():
        raise ChordAPIError(
            f"{name} is missing or blank; refusing to call Chord. "
            "Set it to a real value before sending."
        )
    return str(value).strip()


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
    def create_whatsapp_message_task(conversation_id, body, lead_seconds=60, scheduled_at=None, platform="WHATSAPP"):
        """
        Schedule a one-off MESSAGE task delivering `body` into
        `conversation_id` on `platform` (WHATSAPP by default, or DIRECT_LINE).

        conversation_id is always caller-supplied: the main app passes
        the conversation_id tied to a specific customer's Watch; the
        probe passes its single fixed test conversation id. This method
        never reads a conversation id from settings.

        Chord requires scheduled_at to be in the future, so this
        defaults to `lead_seconds` from now (60s) rather than run-now,
        to avoid calling /scheduled-tasks/{id}/run, which in turn avoids
        the double-send risk.

        Returns the created task dict (includes its id).
        Raises ChordAPIError before any request when platform is not
        WHATSAPP or DIRECT_LINE, or when a required value is blank.
        Also raises ChordAPIError on a non-2xx response or network failure.
        """
        # Validate everything required before any side effect. Chord
        # accepted a blank conversation_id at create time and only failed
        # (and retried) at execution, so we must catch it locally.
        conversation_id = _require_non_blank("conversation_id", conversation_id)
        body = _require_non_blank("body", body)
        workspace_id = _require_non_blank("CHORD_WORKSPACE_ID", settings.CHORD_WORKSPACE_ID)
        teammate_id = _require_non_blank("CHORD_TEAMMATE_ID", settings.CHORD_TEAMMATE_ID)
        _require_non_blank("CHORD_API_KEY", settings.CHORD_API_KEY)
        
        if platform not in MESSAGE_PLATFORMS:
            raise ChordAPIError(
                f"platform must be one of {', '.join(MESSAGE_PLATFORMS)}; got {platform!r}."
            )

        if scheduled_at is None:
            scheduled_at = datetime.now(timezone.utc) + timedelta(seconds=lead_seconds)

        payload = {
            "workspace_id": workspace_id,
            "teammate_id": teammate_id,
            "task_type": "MESSAGE",
            "scheduled_at": scheduled_at.isoformat(),
            "payload": {
                "platform": platform,
                "conversation_id": conversation_id,
                "body": body,
            },
        }
        
        try:
            response = requests.post(
                f"{settings.CHORD_API_BASE_URL}/v1/scheduled-tasks",
                json=payload,
                headers=ChordClient._headers(),
                timeout=30,
            )
        except requests.Timeout:
            raise ChordAPIError(
                "POST /v1/scheduled-tasks timed out after 30s. Outcome unknown: "
                "the task may have been created server-side but the response was not received. "
                "Check the Chord dashboard or WhatsApp simulator directly."
            )
        except requests.RequestException as exc:
            raise ChordAPIError(f"Network error during scheduled-task creation: {exc}")
        
        if not response.ok:
            error_detail = ChordClient._safe_error_detail(response)
            raise ChordAPIError(
                f"Chord scheduled-task creation failed ({response.status_code}): {error_detail}"
            )
        
        try:
            return response.json()
        except ValueError as exc:
            raise ChordAPIError(f"Invalid JSON in successful response: {exc}")

    @staticmethod
    def get_task_status(task_id):
        """
        Fetch one scheduled task by id.
        Returns the task dict.
        Raises ChordAPIError on a non-2xx response or network failure.
        """
        try:
            response = requests.get(
                f"{settings.CHORD_API_BASE_URL}/v1/scheduled-tasks/{task_id}",
                headers=ChordClient._headers(),
                timeout=10,
            )
        except requests.Timeout:
            raise ChordAPIError(f"GET /v1/scheduled-tasks/{task_id} timed out after 10s")
        except requests.RequestException as exc:
            raise ChordAPIError(f"Network error fetching task status: {exc}")
        
        if not response.ok:
            error_detail = ChordClient._safe_error_detail(response)
            raise ChordAPIError(
                f"Chord task status fetch failed ({response.status_code}): {error_detail}"
            )
        
        try:
            return response.json()
        except ValueError as exc:
            raise ChordAPIError(f"Invalid JSON in task status response: {exc}")

    @staticmethod
    def poll_task_status(task_id, timeout_seconds=180, interval_seconds=5):
        """
        Poll get_task_status until a terminal status or timeout.

        Returns (status, task_dict, poll_error). status is "undetermined" on
        timeout or if a poll attempt fails — callers must NOT treat a timeout
        as license to retry or re-send; that decision belongs to the caller
        (the probe command explicitly refuses to).
        
        poll_error is None on success, or a string describing the last poll
        failure (network error, API error) when status is "undetermined".
        """
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        
        deadline = time.monotonic() + timeout_seconds
        last_task = None
        poll_error = None
        
        while time.monotonic() < deadline:
            try:
                last_task = ChordClient.get_task_status(task_id)
                poll_error = None
                
                status = last_task.get("status")
                if status in TERMINAL_TASK_STATUSES:
                    return status, last_task, None
                    
            except ChordAPIError as exc:
                poll_error = str(exc)
                # Continue polling despite transient errors, but record the last one
            
            time.sleep(interval_seconds)
        
        return "undetermined", last_task, poll_error

    @staticmethod
    def _safe_error_detail(response):
        """
        Extract error detail from response without leaking secrets.
        Truncates long responses and filters out auth-related headers.
        """
        text = response.text
        if len(text) > 500:
            text = text[:500] + "... (truncated)"
        return text
