"""
Sends a finished EmailMessage through the active backend, with retries,
either on a background thread (dispatch) or in the current thread
(send_now), and reports the outcome to an optional callback.
"""
import logging
import threading
import time
from typing import Callable

from django.db import close_old_connections

from notifications.email_backends.base import EmailMessage
from notifications.email_backends.factory import get_active_backend

logger = logging.getLogger(__name__)

# Three tries with a 2 second pause, then a 4 second pause, covers a brief
# network or provider hiccup without holding a thread for long. Anything
# longer is left to the worker, which retries whole sends later.
MAX_ATTEMPTS = 3
BASE_DELAY_SECONDS = 2

# The shape of the callback that receives a send's outcome:
# on_result(success, provider_message_id, error_text)
DispatchResultCallback = Callable[[bool, str | None, str], None]


class EmailDispatcher:
    """
    Hands an already-built EmailMessage to the active backend, retrying
    failures with exponential backoff (a 2 second pause, then 4 seconds).

    It is the same dispatcher as in my SchoolOS project, with one addition:
    an optional `on_result` callback. SchoolOS only logs the outcome of a
    send. Here the outcome has to be saved, because an Alert is only marked
    SENT (with Brevo's message id) once Brevo has accepted it, and a FAILED
    alert is what tells the worker to retry.
    """

    @staticmethod
    def dispatch(message: EmailMessage, on_result: DispatchResultCallback | None = None) -> None:
        """
        Sends `message` on a background thread and returns immediately, so
        an MCP tool call or an admin save never waits on the email provider.

        The thread is a daemon thread, so it doesn't stop the server from
        shutting down. The downside is that if the process stops before the
        thread finishes, the result is never recorded and the alert is left
        PENDING. The run_watch_worker command treats an alert that has been
        PENDING for too long as stuck and sends it again. A real deployment
        would use a task queue such as Celery instead of bare threads, so
        queued sends survive restarts.
        """
        thread = threading.Thread(
            target=EmailDispatcher._run_in_thread,
            args=(message, on_result),
            daemon=True,
        )
        thread.start()

    @staticmethod
    def send_now(message: EmailMessage, on_result: DispatchResultCallback | None = None) -> bool:
        """
        Runs the same retry loop in the current thread and returns True if
        the email was sent. The run_watch_worker command uses this (through
        WatchService.retry_failed_alerts) because it needs each result
        before moving on, and it suits tests, where a background thread
        would finish at an unpredictable time.
        """
        return EmailDispatcher._send_with_retries(message, on_result)

    @staticmethod
    def _run_in_thread(message: EmailMessage, on_result: DispatchResultCallback | None) -> None:
        """
        What the background thread runs. Django gives each thread its own
        database connection and normally cleans up at the end of each web
        request, which never happens on this thread. `on_result` writes to
        the database from here, so we clean up ourselves: once before, so we
        don't start on a broken connection, and once after (in `finally`, so
        it happens even if sending raised), so the thread's connection is
        released when the thread ends instead of being left open.
        """
        close_old_connections()
        try:
            EmailDispatcher._send_with_retries(message, on_result)
        finally:
            close_old_connections()

    @staticmethod
    def _send_with_retries(message: EmailMessage, on_result: DispatchResultCallback | None) -> bool:
        """
        Tries up to MAX_ATTEMPTS times, pausing 2s then 4s between tries.
        Reports exactly once through `on_result`: success with the provider
        message id, or failure with the last error's text. A callback that
        raises is logged, never re-raised, so a database problem while
        recording the result can't turn a sent email into a crash.
        """
        recipients = [r["email"] for r in message.to]
        last_error = ""

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                # The backend is fetched inside the try so that a
                # configuration error (for example a blank Brevo key) is
                # recorded as a failed send rather than crashing the thread.
                backend = get_active_backend()
                message_id = backend.send(message)
            # Any exception counts as a failed try. Backends raise many
            # different types (network errors, Brevo API errors), and none of
            # them should stop the retry loop.
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                logger.warning(
                    "Email '%s' to %s failed (attempt %s/%s): %s",
                    message.subject, recipients, attempt, MAX_ATTEMPTS, last_error,
                )
                if attempt < MAX_ATTEMPTS:
                    time.sleep(BASE_DELAY_SECONDS * (2 ** (attempt - 1)))
                continue

            logger.info("Email '%s' sent to %s (message id %s).", message.subject, recipients, message_id)
            EmailDispatcher._report(on_result, True, message_id, "")
            return True

        logger.error("Email '%s' to %s gave up after %s attempts.", message.subject, recipients, MAX_ATTEMPTS)
        EmailDispatcher._report(on_result, False, None, last_error)
        return False

    @staticmethod
    def _report(on_result: DispatchResultCallback | None, success: bool, message_id: str | None, error: str) -> None:
        """
        Calls `on_result` if one was given. Anything it raises is logged and
        swallowed, because by this point the email has already been sent or
        has failed, and an error here must not crash the sending thread.
        """
        if on_result is None:
            return
        try:
            on_result(success, message_id, error)
        except Exception:
            logger.exception("Email result callback failed.")
