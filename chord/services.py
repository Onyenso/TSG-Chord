"""
chord/services.py

A small client for Chord's HTTP API (api.chordhq.xyz). It is used by one
thing only: the test_chord_delivery management command
(chord/management/commands/test_chord_delivery.py).

Why it exists: the original plan was to send customer alerts back into the
WhatsApp chat using Chord's scheduled MESSAGE tasks. Before building on
that, we wrote this client and the probe command to check whether a
scheduled message actually reaches TSG's WhatsApp simulator. We ran it on
both platforms Chord offers for MESSAGE tasks:

  - WHATSAPP: task task_6e5c2280409c4004bc336bf4d893ffcd ended FAILED,
    because the workspace has no WhatsApp connector to deliver through.
  - DIRECT_LINE: task task_a6afde1ae0a54d52b226f8445685b559 ended
    COMPLETED and the message shows up in the thread's turns, but it never
    appeared in the simulator the customer is looking at.

TSG (Emmanuel) confirmed that scheduled messages can't reach the
simulator. So customer alerts are sent by email through Brevo instead
(see the notifications app), and ChordClient is deliberately not wired
into the watch flow. There is no feature flag that switches it back on:
nothing in watches/ or notifications/ imports this module. The README
section on the Chord delivery probe (test_chord_delivery) has the full
write-up.

The API key, base URL, workspace id and teammate id are read from Django
settings because they are the same for the whole deployment. The
conversation id is not a setting: the caller passes it in, because a
real delivery would go to a different conversation per customer. The
probe command is the one place that reads a conversation id from the
environment (CHORD_TEST_CONVERSATION_ID), since it only ever targets a
single test conversation.
"""
import time
from datetime import datetime, timedelta, timezone

import requests
from django.conf import settings

# Once a scheduled task reaches one of these statuses Chord will not change
# it again, so polling can stop.
TERMINAL_TASK_STATUSES = {"COMPLETED", "FAILED", "CANCELLED"}
# The two platforms Chord accepts for a MESSAGE task. We probed both.
MESSAGE_PLATFORMS = ("WHATSAPP", "DIRECT_LINE")


class ChordAPIError(Exception):
    """Raised for any non-2xx response from the Chord API."""


def _require_non_blank(name, value):
    """
    Returns `value` stripped, or raises ChordAPIError if it is missing,
    empty or only whitespace. This runs before any network call so that a
    blank env var (defined in .env but left empty) can never reach Chord
    inside a task payload. The CHORD_* settings default to "" so the app
    can boot without them, which makes this check the thing that stops a
    half-configured probe from calling Chord.
    """
    if value is None or not str(value).strip():
        raise ChordAPIError(
            f"{name} is missing or blank; refusing to call Chord. "
            "Set it to a real value before sending."
        )
    return str(value).strip()


class ChordClient:
    """
    The parts of the Chord API the delivery probe needs: creating a one-off
    scheduled MESSAGE task and polling it until it finishes.

    Credentials and ids are read from Django settings on every call
    (CHORD_API_KEY, CHORD_API_BASE_URL, CHORD_WORKSPACE_ID,
    CHORD_TEAMMATE_ID) rather than stored on an instance, so there is no
    client object to construct. Methods are static and called as
    ChordClient.method(...), which makes it obvious at each call site where
    the code lives.
    """

    @staticmethod
    def _headers():
        """
        Headers for every Chord request. Chord authenticates API calls with
        the workspace API key sent as a Bearer token.
        """
        return {
            "Authorization": f"Bearer {settings.CHORD_API_KEY}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def create_whatsapp_message_task(conversation_id, body, lead_seconds=60, scheduled_at=None, platform="WHATSAPP"):
        """
        Schedules a one-off MESSAGE task that delivers `body` into
        `conversation_id` on `platform` (WHATSAPP by default, or DIRECT_LINE).

        The conversation id always comes from the caller. Today the only
        caller is the test_chord_delivery probe, which passes its single
        test conversation id. This method never reads a conversation id
        from settings, because a conversation belongs to one customer and
        is not a deployment-wide value.

        Chord requires scheduled_at to be in the future. So instead of
        creating the task and then forcing it with
        /scheduled-tasks/{id}/run, we schedule it `lead_seconds` from now
        (60 seconds by default) and let Chord run it on its own. Using the
        run endpoint as well would risk the same message being sent twice:
        once by the forced run and once at the scheduled time.

        Returns the created task dict (includes its id).
        Raises ChordAPIError before any request when platform is not
        WHATSAPP or DIRECT_LINE, or when a required value is blank.
        Also raises ChordAPIError on a non-2xx response or network failure.
        """
        # Validate everything before any side effect. Chord accepted a
        # blank conversation_id when the task was created and only failed
        # (and kept retrying) when it tried to run it, so a blank value has
        # to be caught here, before the request is made.
        conversation_id = _require_non_blank("conversation_id", conversation_id)
        body = _require_non_blank("body", body)
        workspace_id = _require_non_blank("CHORD_WORKSPACE_ID", settings.CHORD_WORKSPACE_ID)
        teammate_id = _require_non_blank("CHORD_TEAMMATE_ID", settings.CHORD_TEAMMATE_ID)
        _require_non_blank("CHORD_API_KEY", settings.CHORD_API_KEY)
        
        if platform not in MESSAGE_PLATFORMS:
            raise ChordAPIError(
                f"platform must be one of {', '.join(MESSAGE_PLATFORMS)}; got {platform!r}."
            )

        # Times are sent in UTC with an explicit offset (isoformat on an
        # aware datetime) so Chord can't misread them as local time.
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
        # A timeout on the POST is reported separately from other network
        # errors because the task may still have been created on Chord's
        # side. The probe command looks for "Outcome unknown" in this message
        # and refuses to resend, so a retry can't produce a duplicate message.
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
        Fetches one scheduled task by id and returns it as a dict.
        Raises ChordAPIError on a non-2xx response or a network failure.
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
        Calls get_task_status every `interval_seconds` until the task reaches
        a terminal status or `timeout_seconds` runs out.

        Returns (status, task_dict, poll_error). status is "undetermined" when
        we ran out of time before seeing a terminal status. An undetermined
        result does not mean the message failed: the task may still run or
        may already have delivered. So this method never resends anything,
        and the probe command does not either. It prints the task id so the
        result can be checked by hand.

        poll_error is None when the last poll succeeded, or the text of the
        last poll failure (network or API error) when status is
        "undetermined".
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
                # One failed poll is usually a passing network problem, so we
                # keep polling until the deadline and only remember the most
                # recent error to report if we never get a terminal status.
            
            time.sleep(interval_seconds)
        
        return "undetermined", last_task, poll_error

    @staticmethod
    def _safe_error_detail(response):
        """
        Returns the response body for an error message, cut to 500
        characters so a large HTML error page doesn't flood the terminal.
        Only the body is used, never the request headers, so the API key
        is not echoed into error messages.
        """
        text = response.text
        if len(text) > 500:
            text = text[:500] + "... (truncated)"
        return text
