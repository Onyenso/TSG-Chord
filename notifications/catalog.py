"""
notifications/catalog.py

The list of emails this app sends. Each kind of email is one
NotificationDefinition: its subject line and its HTML template. Code that
sends an email picks a definition from here and supplies the context, so
the wording of every email lives in one place.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class NotificationDefinition:
    """
    One kind of email this app sends. `subject` is a str.format template
    filled from the same context as the HTML template, so every placeholder
    in it must be present in that context, or building the email raises
    KeyError. frozen=True makes definitions read-only, since they are
    shared constants.
    """
    notification_type: str
    subject: str
    template_name: str


# Sent when a watch is created.
# Context: watch_code, criteria (str), max_price (str, pre-formatted),
# expires_on (str), cancel_url
WATCH_CONFIRMATION = NotificationDefinition(
    notification_type="watch_confirmation",
    subject="Your Slot device watch is set (code {watch_code})",
    template_name="notifications/watch_confirmation.html",
)

# Sent when a stock item matches a watch.
# Context: watch_code, item_name, item_category ("Phone" or "Laptop"),
# price (str, pre-formatted), item_specs (str), criteria (str), cancel_url
PRICE_ALERT = NotificationDefinition(
    notification_type="price_alert",
    subject="A device matching your watch is available: {item_name}",
    template_name="notifications/price_alert.html",
)
