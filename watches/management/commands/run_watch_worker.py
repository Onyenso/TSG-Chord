"""
The background worker: expires lapsed watches and retries alert emails
that failed or got stuck (see WatchService.run_maintenance).

It follows the same pattern as run_sms_worker in my SchoolOS project, and
has two modes:

  python manage.py run_watch_worker --once
      One pass, then exit. This is what the deployment's scheduler runs,
      e.g. a Railway cron job every five minutes (*/5 * * * *).

  python manage.py run_watch_worker
      Loops until stopped with Ctrl-C, running a pass every --sleep
      seconds. This is for local testing: anyone running the project on
      their own machine can see expiry and retries working without
      deploying a worker or setting up cron.
"""
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections, connections

from watches.services import WatchService


class Command(BaseCommand):
    help = "Expires lapsed watches and retries failed alert emails. --once runs one pass and exits."

    def add_arguments(self, parser):
        parser.add_argument(
            '--once',
            action='store_true',
            help='Run one pass, then exit. Required for cron.',
        )
        parser.add_argument(
            '--sleep',
            type=int,
            default=60,
            help='Seconds to wait between passes when --once is not set.',
        )

    def handle(self, *args, **options):
        """
        Runs WatchService.run_maintenance, once or in a loop.

        With --once it runs one pass, closes every database connection and
        returns, so the process exits cleanly. A cron job expects its
        command to finish: one that stayed up could still be running when
        the next run is due, and the scheduler may skip that run.

        Without --once it loops for local development until Ctrl-C.
        """
        if options['once']:
            result = WatchService.run_maintenance()
            self.stdout.write(self._summary(result))
            connections.close_all()
            return
        
        self.stdout.write("Watch worker looping. Stop with Ctrl-C.")
        while True:
            # This process can run for hours. Django normally recycles its
            # database connection at the end of each web request, but there
            # are no requests here, so this does it once per pass and a
            # connection the database has dropped is never reused.
            close_old_connections()
            result = WatchService.run_maintenance()
            
            if result["expired"] or result["retried"]:
                self.stdout.write(self._summary(result))
            time.sleep(options['sleep'])

    @staticmethod
    def _summary(result: dict) -> str:
        return (
            f"Expired {result['expired']} watch(es); "
            f"retried {result['retried']} alert(s), {result['sent']} sent."
        )
