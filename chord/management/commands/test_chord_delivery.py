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
from django.core.management.base import BaseCommand

from chord.services import ChordAPIError, ChordClient

DEFAULT_BODY = "Chord delivery probe \u2014 if you see this in the simulator, scheduled-task MESSAGE delivery works."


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
            default=90,
            help="Seconds to poll for a terminal task status before giving up (default 90).",
        )

    def handle(self, *args, **options):
        conversation_id = config("CHORD_TEST_CONVERSATION_ID")
        body = options["body"]

        if not options["send"]:
            self.stdout.write(self.style.WARNING("PREVIEW only (pass --send to actually submit)"))
            self.stdout.write(f"  workspace_id:     {settings.CHORD_WORKSPACE_ID}")
            self.stdout.write(f"  teammate_id:      {settings.CHORD_TEAMMATE_ID}")
            self.stdout.write(f"  conversation_id:  {conversation_id}  (test-only, from CHORD_TEST_CONVERSATION_ID)")
            self.stdout.write(f"  body:             {body}")
            self.stdout.write("  task_type:        MESSAGE")
            self.stdout.write("  platform:         WHATSAPP")
            self.stdout.write("  scheduled_at:     now + 60s")
            return

        try:
            task = ChordClient.create_whatsapp_message_task(conversation_id=conversation_id, body=body)
        except ChordAPIError as exc:
            self.stderr.write(self.style.ERROR(f"Submission failed: {exc}"))
            return

        task_id = task.get("id")
        if not task_id:
            self.stderr.write(self.style.ERROR(f"No task id in response: {task}"))
            return

        self.stdout.write(self.style.SUCCESS(f"Task created: {task_id}"))
        self.stdout.write("Submitted exactly once. Polling for status (will NOT re-send on timeout)...")

        status, last_task = ChordClient.poll_task_status(task_id, timeout_seconds=options["timeout"])

        if status == "undetermined":
            self.stdout.write(self.style.WARNING(
                f"Polling timed out after {options['timeout']}s \u2014 status undetermined. "
                "No second send was made. Check the WhatsApp simulator directly for actual receipt."
            ))
        else:
            self.stdout.write(f"Final polled status: {status}")
            self.stdout.write(self.style.WARNING(
                "Poll status is not the ground truth \u2014 confirm real receipt in the WhatsApp simulator."
            ))
