"""
notifications/services.py

Turns a NotificationDefinition (notifications/catalog.py) plus context
into a finished email and hands it to EmailDispatcher to send. Each layer
has one job: this one composes the email, the dispatcher handles retries
and threading, and the backends only deliver.
"""
import re

from django.template.loader import render_to_string
from django.utils.html import strip_tags

from notifications.catalog import NotificationDefinition
from notifications.dispatch import DispatchResultCallback, EmailDispatcher
from notifications.email_backends.base import EmailMessage


class EmailService:
    """
    Composes an email from a NotificationDefinition plus context, then hands
    it to EmailDispatcher. This is the only place email templates are
    rendered. The backends only ever receive the finished EmailMessage, so
    switching from Brevo to another provider never touches the templates.
    """

    @staticmethod
    def build_message(
        definition: NotificationDefinition,
        to_email: str,
        context: dict,
        to_name: str | None = None
    ) -> EmailMessage:
        """
        Renders the HTML template and builds the plain-text version from it,
        so every email carries both. Mail clients that don't show HTML use
        the text part, and spam filters treat HTML-only mail with more
        suspicion.

        The text is made by stripping the HTML tags. That leaves runs of
        blank lines where the template's indented markup was, so the regex
        squeezes any run of blank lines down to a single blank line.

        This only builds the message; it sends nothing. WatchService uses it
        directly for alerts, because an alert can be sent either in the
        background or synchronously (by the worker).
        """
        html_content = render_to_string(definition.template_name, context)
        text_content = re.sub(r"\n\s*\n+", "\n\n", strip_tags(html_content)).strip()
        recipient = {"email": to_email}

        if to_name:
            recipient["name"] = to_name

        return EmailMessage(
            to=[recipient],
            subject=definition.subject.format(**context),
            html_content=html_content,
            text_content=text_content,
        )

    @staticmethod
    def send(
        definition: NotificationDefinition,
        to_email: str,
        context: dict,
        *,
        to_name: str | None = None,
        on_result: DispatchResultCallback | None = None,
    ) -> None:
        """
        Builds the message and sends it in the background, then returns
        straight away. `on_result` is called when sending finishes, with
        the outcome (see EmailDispatcher).
        """
        message = EmailService.build_message(definition, to_email, context, to_name)
        EmailDispatcher.dispatch(message, on_result=on_result)
