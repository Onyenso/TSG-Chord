from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class EmailMessage:
    """
    One outgoing email, already rendered, in a form that doesn't depend on
    any provider. EmailService builds it once and hands it to whichever
    EmailBackend is active. Backends never see Django templates, only this
    finished message.

    `to`, `cc` and `bcc` are lists of {"email": ..., "name": ...} dicts.
    That is the shape Brevo's API takes, so the Brevo backend can pass them
    through unchanged. "name" is optional.
    """
    to: list[dict]
    subject: str
    html_content: str
    text_content: str
    sender_name: str | None = None
    sender_email: str | None = None
    cc: list[dict] = field(default_factory=list)
    bcc: list[dict] = field(default_factory=list)
    reply_to: dict | None = None


class EmailBackend(ABC):
    """
    The interface every email provider implements. A backend is only
    responsible for delivery. Composition (templates, subject, context)
    happens earlier, in EmailService. Adding a provider means writing one
    subclass and registering it in factory.py; nothing else changes.
    """

    @abstractmethod
    def send(self, message: EmailMessage) -> str | None:
        """
        Sends `message` through this backend's provider. It must raise on
        any failure (network, auth, API error) rather than return a falsy
        value, because EmailDispatcher only retries when an exception is
        raised. A failure that returned quietly would be recorded as sent.

        Returns the provider's message id when it gives one (Brevo does), or
        None. Unlike in SchoolOS, that id is stored on the Alert, so a sent
        alert can be traced to the exact message in Brevo's logs.
        """
        ...