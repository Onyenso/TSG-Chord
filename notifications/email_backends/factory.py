from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from notifications.email_backends.base import EmailBackend
from notifications.email_backends.brevo import BrevoBackend
from notifications.email_backends.console import ConsoleBackend

# Maps the EMAIL_BACKEND_NAME setting to a backend class. Adding a new email
# provider means implementing EmailBackend in its own module under
# email_backends/ and registering it here under a new name. Nothing else in
# the app changes.
_BACKEND_REGISTRY: dict[str, type[EmailBackend]] = {
    'brevo': BrevoBackend,
    'console': ConsoleBackend,
}

_backend_instance: EmailBackend | None = None


def get_active_backend() -> EmailBackend:
    """
    Returns the one EmailBackend this process uses, chosen by
    settings.EMAIL_BACKEND_NAME. It is created the first time it is needed
    (not at import), so importing this module never fails over email
    settings, and then reused, because a backend only holds client setup
    and there is no reason to rebuild it for every email.

    Raises ImproperlyConfigured if EMAIL_BACKEND_NAME doesn't match a
    registered backend.

    Because the backend is cached, changing EMAIL_BACKEND_NAME needs a
    process restart to take effect.
    """
    global _backend_instance
    if _backend_instance is None:
        name = settings.EMAIL_BACKEND_NAME
        backend_cls = _BACKEND_REGISTRY.get(name)
        if backend_cls is None:
            raise ImproperlyConfigured(
                f"Unknown EMAIL_BACKEND_NAME '{name}'. Valid options: {list(_BACKEND_REGISTRY)}."
            )
        _backend_instance = backend_cls()
    return _backend_instance
