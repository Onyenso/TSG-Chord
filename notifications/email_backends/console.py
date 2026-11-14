import logging

from notifications.email_backends.base import EmailBackend, EmailMessage

logger = logging.getLogger(__name__)


class ConsoleBackend(EmailBackend):
    """
    A backend that sends nothing, for tests and local work
    (EMAIL_BACKEND_NAME='console', the default). It logs the subject and
    recipients and returns straight away, without contacting Brevo or any
    other provider.

    It works as a safety switch in settings: as long as the backend is
    'console', no code path, including a test that forgets to mock email,
    can send a real email.
    """

    def send(self, message: EmailMessage) -> str | None:
        """Logs `message`'s subject and recipients. Never raises, never sends anything. Returns None."""
        logger.info(
            "ConsoleBackend: '%s' -> %s",
            message.subject,
            [r["email"] for r in message.to],
        )
        return None
