import brevo_python
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from notifications.email_backends.base import EmailBackend, EmailMessage


class BrevoBackend(EmailBackend):
    """
    Sends email through Brevo's transactional email API, using Brevo's
    official Python client (brevo_python).
    """

    def __init__(self):
        """
        Sets up the Brevo API client. This runs once per process, because
        the factory creates a single backend and reuses it.

        Raises ImproperlyConfigured when BREVO_API_KEY or DEFAULT_FROM_EMAIL
        is blank, so a missing setting fails at the first send with a
        message naming it, instead of as an unexplained 401 from Brevo.
        """
        if not str(settings.BREVO_API_KEY).strip():
            raise ImproperlyConfigured("BREVO_API_KEY is blank but EMAIL_BACKEND_NAME is 'brevo'.")
        if not str(settings.DEFAULT_FROM_EMAIL).strip():
            raise ImproperlyConfigured("DEFAULT_FROM_EMAIL is blank but EMAIL_BACKEND_NAME is 'brevo'.")

        configuration = brevo_python.Configuration()
        configuration.api_key['api-key'] = settings.BREVO_API_KEY
        self._api = brevo_python.TransactionalEmailsApi(brevo_python.ApiClient(configuration))

    def send(self, message: EmailMessage) -> str | None:
        """
        Sends `message` through Brevo with both the HTML and the plain-text
        parts. Returns Brevo's message id. On failure it raises
        brevo_python.rest.ApiException (or the underlying request error).
        It doesn't retry by itself; EmailDispatcher does that.
        """
        # A message can name its own sender, but none of ours do today, so
        # every email goes out from the configured DEFAULT_FROM_NAME and
        # DEFAULT_FROM_EMAIL. Brevo only sends from addresses verified in the
        # Brevo account.
        sender = {
            "name": message.sender_name or settings.DEFAULT_FROM_NAME,
            "email": message.sender_email or settings.DEFAULT_FROM_EMAIL,
        }
        send_smtp_email = brevo_python.SendSmtpEmail(
            to=message.to,
            # Empty lists are passed as None, so the field is left out of the
            # request instead of being sent as an empty list.
            cc=message.cc or None,
            bcc=message.bcc or None,
            reply_to=message.reply_to,
            html_content=message.html_content,
            text_content=message.text_content,
            sender=sender,
            subject=message.subject,
        )
        response = self._api.send_transac_email(send_smtp_email)
        return getattr(response, "message_id", None)
