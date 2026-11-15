"""
chord/management/commands/test_chord_delivery.py

A one-off probe that answers one question: does a message scheduled
through Chord's /v1/scheduled-tasks API (task_type MESSAGE) actually reach
TSG's WhatsApp simulator?

We ran it with --platform WHATSAPP and --platform DIRECT_LINE. WHATSAPP
ended FAILED (no WhatsApp connector in the workspace). DIRECT_LINE ended
COMPLETED and the message appears in the thread's turns, but it never
showed in the simulator. TSG confirmed scheduled messages can't reach the
simulator, which is why customer alerts go out by email instead. The
task ids are in the README's Probes section, and the full write-up is in
docs/field-notes.md.

The probe targets one fixed test conversation, read from the
CHORD_TEST_CONVERSATION_ID env var. This is the only place in the
project that reads a conversation id from the environment. A real
per-customer delivery would need each customer's own conversation id,
which a single setting can't hold.

Like the other management commands, this one stays thin: every Chord API
call lives in chord.services.ChordClient, and this file only turns
command-line flags into calls on it and prints the results.

Usage:
    python manage.py test_chord_delivery                  # preview only
    python manage.py test_chord_delivery --send           # really send
    python manage.py test_chord_delivery --send --platform DIRECT_LINE
"""
from decouple import config
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from chord.services import MESSAGE_PLATFORMS, ChordAPIError, ChordClient

# Written so that anyone who sees it in the simulator knows what it is.
DEFAULT_BODY = "Chord delivery probe — if you see this in the simulator, scheduled-task MESSAGE delivery works."


class Command(BaseCommand):
    help = (
        "Probe Chord's scheduled-task delivery path by sending a one-off "
        "WhatsApp MESSAGE task to a fixed test conversation. Preview-only "
        "by default; requires --send to actually call the API."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--body",
            default=DEFAULT_BODY,
            help="Message body to send. Defaults to a generic probe message.",
        )
        parser.add_argument(
            "--send",
            action="store_true",
            help="Actually submit the task. Without this flag, only previews the payload.",
        )
        parser.add_argument(
            "--timeout",
            type=int,
            default=180,
            help="Seconds to poll for a terminal task status before giving up (default 180).",
        )
        parser.add_argument(
            "--platform",
            default="WHATSAPP",
            choices=MESSAGE_PLATFORMS,
            help="Delivery platform. WHATSAPP (default) or DIRECT_LINE.",
        )

    def handle(self, *args, **options):
        # Every check below runs before anything is sent, so a bad flag or a
        # missing setting fails the command without creating a Chord task.
        timeout_seconds = options["timeout"]
        if timeout_seconds <= 0:
            raise CommandError("--timeout must be positive")

        # Read straight from the environment with decouple instead of from
        # Django settings, so the project's settings never carry a
        # conversation id.
        try:
            conversation_id = config("CHORD_TEST_CONVERSATION_ID")
        except Exception as exc:
            raise CommandError(f"CHORD_TEST_CONVERSATION_ID not configured: {exc}")
        if not conversation_id.strip():
            # The variable exists in .env but is empty. Stop before the
            # preview or the POST, since a blank id is exactly what Chord
            # accepts at creation and then fails on later.
            raise CommandError("CHORD_TEST_CONVERSATION_ID is set but blank; refusing to continue.")
        conversation_id = conversation_id.strip()

        body = options["body"]
        platform = options["platform"]

        # Without --send we only print what would be sent. Sending is opt-in
        # because every real run creates a task in the Chord workspace.
        if not options["send"]:
            self.stdout.write(self.style.WARNING("PREVIEW only (pass --send to actually submit)"))
            try:
                self.stdout.write(f"  workspace_id:     {settings.CHORD_WORKSPACE_ID}")
                self.stdout.write(f"  teammate_id:      {settings.CHORD_TEAMMATE_ID}")
                self.stdout.write(f"  conversation_id:  {conversation_id}  (test-only, from CHORD_TEST_CONVERSATION_ID)")
                self.stdout.write(f"  body:             {body}")
                self.stdout.write("  task_type:        MESSAGE")
                self.stdout.write(f"  platform:         {platform}")
                self.stdout.write("  scheduled_at:     now + 60s")
            except Exception as exc:
                self.stdout.write(self.style.WARNING(
                    f"Preview incomplete (missing settings): {exc}"
                ))
            return

        try:
            task = ChordClient.create_whatsapp_message_task(
                conversation_id=conversation_id,
                body=body,
                platform=platform,
            )
        except ChordAPIError as exc:
            error_msg = str(exc)
            # "Outcome unknown" is the message ChordClient uses when the POST
            # timed out. The task may exist on Chord's side, so we stop here
            # rather than resend and risk delivering the message twice.
            if "Outcome unknown" in error_msg:
                self.stderr.write(self.style.WARNING(f"Submission outcome unknown: {exc}"))
                self.stderr.write("The POST request timed out. The task may or may not have been created.")
                self.stderr.write("Check the Chord dashboard or WhatsApp simulator directly.")
                raise CommandError("Cannot proceed without task_id")
            else:
                self.stderr.write(self.style.ERROR(f"Submission failed: {exc}"))
                raise CommandError("Chord API returned an error")

        task_id = task.get("id")
        if not task_id:
            self.stderr.write(self.style.ERROR(f"No task id in response: {task}"))
            raise CommandError(
                "Response missing task id; cannot confirm or poll the task."
            )

        self.stdout.write(self.style.SUCCESS(f"Task created: {task_id}"))
        self.stdout.write(
            f"Task submitted. Polling for up to {timeout_seconds}s "
            "(Chord may retry failed delivery attempts)..."
        )

        # Chord retries a failed delivery on its own, so the task can sit in
        # a non-terminal status for a while. We poll until it settles or the
        # timeout runs out.
        status, last_task, poll_error = ChordClient.poll_task_status(
            task_id,
            timeout_seconds=timeout_seconds
        )

        if status == "undetermined":
            self.stdout.write(self.style.WARNING(
                f"Polling timed out or encountered errors after {timeout_seconds}s — status undetermined."
            ))
            if poll_error:
                self.stdout.write(f"Last poll error: {poll_error}")
            self.stdout.write(
                f"Task ID for manual reconciliation: {task_id}\n"
                "Check the WhatsApp simulator directly for actual receipt."
            )
        elif status in ("FAILED", "CANCELLED"):
            self.stdout.write(self.style.ERROR(f"Terminal status: {status}"))
            if last_task and last_task.get("last_error"):
                error_detail = str(last_task["last_error"])[:500]
                self.stdout.write(f"Chord reported error: {error_detail}")
            self.stdout.write(f"Task ID: {task_id}")
            raise CommandError(f"Task reached terminal failure state: {status}")
        else:
            # COMPLETED only means Chord ran the task. The DIRECT_LINE run
            # showed that a COMPLETED message can still be missing from the
            # simulator, so the output says to check the simulator itself.
            self.stdout.write(self.style.SUCCESS(f"Terminal status: {status}"))
            self.stdout.write(self.style.WARNING(
                "Polled status is not ground truth — confirm real receipt in the WhatsApp simulator."
            ))
            self.stdout.write(f"Task ID: {task_id}")
