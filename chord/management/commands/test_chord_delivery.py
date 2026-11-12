"""
chord/management/commands/test_chord_delivery.py

One-off probe: can Chord's /v1/scheduled-tasks MESSAGE+WHATSAPP path
actually deliver into TSG's WhatsApp simulator? Targets a single fixed
test conversation (CHORD_TEST_CONVERSATION_ID) — this is the ONLY place
in the project a conversation id is allowed to come from env/settings.
The main app must never do this; per-watch delivery derives the
conversation id from the customer's own record, not a setting.

Stays thin per project convention: all Chord API logic lives in
chord.services.ChordClient, this command just wires flags to it.
"""
from decouple import config
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from chord.services import MESSAGE_PLATFORMS, ChordAPIError, ChordClient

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
        timeout_seconds = options["timeout"]
        if timeout_seconds <= 0:
            raise CommandError("--timeout must be positive")
        
        try:
            conversation_id = config("CHORD_TEST_CONVERSATION_ID")
        except Exception as exc:
            raise CommandError(f"CHORD_TEST_CONVERSATION_ID not configured: {exc}")
        if not conversation_id.strip():
            # Defined-but-blank env var: fail before preview or POST.
            raise CommandError("CHORD_TEST_CONVERSATION_ID is set but blank; refusing to continue.")
        conversation_id = conversation_id.strip()
        
        body = options["body"]
        platform = options["platform"]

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
            self.stdout.write(self.style.SUCCESS(f"Terminal status: {status}"))
            self.stdout.write(self.style.WARNING(
                "Polled status is not ground truth — confirm real receipt in the WhatsApp simulator."
            ))
            self.stdout.write(f"Task ID: {task_id}")
