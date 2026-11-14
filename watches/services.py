"""
All of the watch logic lives in WatchService: searching stock, creating,
checking and cancelling watches, matching new or repriced stock against
watches, sending the alert and confirmation emails, the signed cancel
links, and the maintenance the worker runs.

Everything that calls into this module is thin on purpose: the MCP tools
(chord/mcp_server.py), the post_save signal (watches/signals.py), the
cancel view (watches/views.py) and the run_watch_worker command. So the
rules are written once, here, and every entry point behaves the same.
"""
import re
import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core import signing
from django.db.models import F, Q, QuerySet
from django.urls import reverse
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from notifications.dispatch import EmailDispatcher
from notifications.services import EmailService
from notifications.catalog import PRICE_ALERT, WATCH_CONFIRMATION
from watches.models import Alert, Category, StockItem, Watch

logger = logging.getLogger(__name__)


MAX_ACTIVE_WATCHES_PER_EMAIL = 5
SEARCH_RESULT_LIMIT = 5
MAX_ALERT_ATTEMPTS = 5       # send_alert calls; each already retries 3 times inside the dispatcher
STALE_PENDING_MINUTES = 10   # a PENDING alert untouched this long lost its thread (process restart)


class WatchError(Exception):
    """
    A problem the customer can fix, such as a bad email or a missing price.
    The message is written to be relayed in chat as-is, so the MCP tools
    return it to the agent instead of treating it as a server error.
    """


class WatchService:
    """
    The service layer for watches. Everything is a static method, called as
    WatchService.method(...), so every call site shows where the code it
    calls lives. Methods starting with an underscore are only used inside
    this class.
    """

    # The salt keeps a cancel token from being valid for any other signed
    # value in the app. Django signing mixes the salt into the signature, so
    # a value signed with SECRET_KEY for some other purpose can't be passed
    # off as a cancel token.
    CANCEL_TOKEN_SALT = "watches.cancel"

    @staticmethod
    def _format_naira(amount: Decimal) -> str:
        """
        Formats a price as whole naira with thousands separators, e.g.
        ₦650,000. Every price shown in chat or email goes through here, so
        they all look the same.
        """
        return f"₦{amount:,.0f}"

    @staticmethod
    def _make_cancel_token(watch: Watch) -> str:
        """
        Builds the token used in cancel links: the watch code, signed with
        SECRET_KEY. This is what lets a customer cancel from an email without
        logging in. Anyone can read the code inside the token, but nobody can
        make a valid token for a different code without SECRET_KEY, so a
        link only ever works for the watch it was sent for.

        The token has no expiry of its own because the watch already
        expires. Once if the watch is cancelled or expired, the link just says so.
        """
        return signing.dumps(watch.code, salt=WatchService.CANCEL_TOKEN_SALT)

    @staticmethod
    def read_cancel_token(token: str) -> Watch | None:
        """
        Returns the watch a cancel token was issued for, or None if the token
        is forged or mangled (the signature doesn't match) or the watch no
        longer exists.
        """
        try:
            code = signing.loads(token, salt=WatchService.CANCEL_TOKEN_SALT)
        except signing.BadSignature:
            return None
        return Watch.objects.filter(code=code).first()

    @staticmethod
    def _build_cancel_url(watch: Watch) -> str:
        """
        Full cancel URL for an email. Emails are built outside any request
        (often in a background thread), so there is no request to take the
        host from. PUBLIC_BASE_URL supplies it: the ngrok domain locally, the
        deployed domain in production.
        """
        path = reverse("watches:cancel", args=[WatchService._make_cancel_token(watch)])
        return f"{settings.PUBLIC_BASE_URL.rstrip('/')}{path}"

    @staticmethod
    def cancel_watch(watch: Watch) -> bool:
        """
        Cancels an active watch and returns True. Returns False and changes
        nothing if it was already cancelled or expired, so callers can tell
        the customer which. The cancel link view and the cancel_watch MCP tool
        both use this, so the two ways of cancelling behave the same.

        """
        if watch.status != Watch.Status.ACTIVE:
            return False
        
        watch.status = Watch.Status.CANCELLED
        watch.cancelled_at = timezone.now()
        watch.save(update_fields=["status", "cancelled_at"])
        return True

    @staticmethod
    def _matching_watches(item: StockItem) -> QuerySet[Watch]:
        """
        Active watches this item satisfies and that haven't been alerted
        about it yet. A blank category or brand, or an empty minimum, on the
        watch means "any", which is why each criterion is an OR: either the
        watch didn't set it, or the item meets it. Brand is compared
        case-insensitively because "lenovo" and "Lenovo" are the same brand.
        Category can be compared exactly, because _clean_category only ever
        stores the lower-case values from Category.

        The final exclude() drops watches that already have an Alert for
        this item, so a re-save doesn't email the same person about the same
        device again.
        """
        return (
            Watch.objects.active()
            .filter(max_price__gte=item.price)
            # Without this line a laptop watch would be emailed about a
            # cheap phone from the same brand.
            .filter(Q(category="") | Q(category=item.category))
            .filter(Q(brand="") | Q(brand__iexact=item.brand))
            .filter(Q(min_ram_gb__isnull=True) | Q(min_ram_gb__lte=item.ram_gb))
            .filter(Q(min_storage_gb__isnull=True) | Q(min_storage_gb__lte=item.storage_gb))
            .exclude(alerts__stock_item=item)
        )

    @staticmethod
    def match_stock_item(item_id: int) -> list[Alert]:
        """
        Runs after a StockItem save has been committed (see
        watches/signals.py). Creates one Alert for each watch the item newly
        matches and sends each alert email in the background.

        Matching runs on save, not on a schedule, so the customer gets the
        email within seconds of the stock or price change. The email itself
        goes to a background thread so the admin save doesn't wait on the
        email provider. In a real deployment both would go to a task queue
        (for example Celery), which survives restarts; the thread plus the
        worker's retry of stuck alerts stands in for that here.

        Two saves close together can both find the same watch before either
        has created its Alert. get_or_create plus the unique (watch,
        stock_item) constraint means only one of them creates the row, and
        only the one that created it sends the email.
        """
        item = StockItem.objects.filter(pk=item_id).first()
        if item is None or not item.in_stock:
            return []

        new_alerts = []
        for watch in WatchService._matching_watches(item):
            alert, created = Alert.objects.get_or_create(
                watch=watch,
                stock_item=item,
                defaults={"price_at_match": item.price},
            )
            if created:
                new_alerts.append(alert)

        # Sending starts only once every Alert row exists, so a slow send
        # can't hold up recording the other matches.
        for alert in new_alerts:
            WatchService.send_alert(alert)

        if new_alerts:
            logger.info("Stock item %s matched %s watch(es).", item_id, len(new_alerts))
        return new_alerts

    @staticmethod
    def _alert_result_recorder(alert_id: int):
        """
        Builds the on_result callback the dispatcher calls once a send has
        finished, to record the outcome on the Alert.

        It holds only the alert's id, not the Alert object, and writes with
        a single UPDATE by primary key. The callback usually runs on the
        dispatcher's background thread, and an object loaded on another
        thread may be out of date by then. A targeted UPDATE changes only
        the columns we name and doesn't overwrite anything else with stale
        values.

        QuerySet.update() goes straight to SQL and skips the model's save(),
        so auto_now on updated_at does not fire. That is why updated_at is
        set by hand in every update() in this class. The worker relies on it
        to tell a send in progress from a stuck one.
        """
        def on_result(success: bool, message_id: str | None, error: str) -> None:
            if success:
                Alert.objects.filter(pk=alert_id).update(
                    status=Alert.Status.SENT,
                    provider_message_id=message_id or "",
                    last_error="",
                    sent_at=timezone.now(),
                    updated_at=timezone.now(),
                )
            else:
                # The error text is capped so an unexpectedly long provider
                # response can't bloat the row.
                Alert.objects.filter(pk=alert_id).update(
                    status=Alert.Status.FAILED,
                    last_error=error[:2000],
                    updated_at=timezone.now()
                )
        return on_result

    @staticmethod
    def send_alert(alert: Alert, *, synchronous: bool = False) -> bool | None:
        """
        The first send of a new alert, right after matching. It counts the
        attempt and marks the alert PENDING before emailing, so an alert
        whose thread dies part way is still counted and can be found by the
        worker later.

        By default the email is sent on a background thread and this returns
        None straight away. With synchronous=True it sends in the current
        thread and returns True or False, for callers that need the result,
        such as tests.

        Retries do not come through here: retry_failed_alerts counts the
        attempt itself as part of claiming the alert, then calls
        _deliver_alert directly.
        """
        Alert.objects.filter(pk=alert.pk).update(
            attempts=F("attempts") + 1,
            status=Alert.Status.PENDING,
            updated_at=timezone.now(),
        )
        return WatchService._deliver_alert(alert, synchronous=synchronous)

    @staticmethod
    def _deliver_alert(alert: Alert, *, synchronous: bool) -> bool | None:
        """
        Builds and sends the alert email for `alert`. It does not touch the
        attempt count; the caller has already counted this attempt. The
        outcome is written to the Alert by the on_result callback.
        """
        watch, item = alert.watch, alert.stock_item
        context = {
            "watch_code": watch.code,
            "item_name": str(item),
            # Shown next to the name because some names don't say what the
            # device is ("Xiaomi 14T"), and a watch with no category could
            # match either kind.
            "item_category": item.get_category_display(),
            "item_specs": item.specs_display(),
            "price": WatchService._format_naira(alert.price_at_match),
            "criteria": watch.criteria_display(),
            "cancel_url": WatchService._build_cancel_url(watch),
        }
        message = EmailService.build_message(PRICE_ALERT, watch.email, context)
        on_result = WatchService._alert_result_recorder(alert.pk)

        if synchronous:
            return EmailDispatcher.send_now(message, on_result=on_result)
        EmailDispatcher.dispatch(message, on_result=on_result)
        return None
    
    # Formatting

    @staticmethod
    def _format_date(value) -> str:
        """
        Formats a date like '13 Dec 2026', with no leading zero on the day.
        Used in chat replies and the confirmation email.
        """
        return value.strftime("%d %b %Y").lstrip("0")

    @staticmethod
    def describe_item(item: StockItem) -> dict:
        """
        How a stock item is shown to the Chord agent. A small dict with the
        price already formatted, so the model repeats it as given instead of
        formatting numbers itself.
        """
        return {
            "name": str(item),
            # Sent as its own field so the agent can tell a phone from a
            # laptop without guessing from the model name.
            "category": item.get_category_display(),
            "specs": item.specs_display(),
            "price": WatchService._format_naira(item.price),
            "in_stock": item.in_stock,
        }

    @staticmethod
    def describe_watch(watch: Watch, *, recent_alerts: int = 5) -> dict:
        """
        A watch plus its most recent alerts. This is the answer when a
        customer asks in chat whether there is any news on their watch.
        Each alert shows the price when we matched it and the price now, and
        whether the item is still in stock, because both may have changed
        since the email went out.
        """
        alerts = watch.alerts.select_related("stock_item")[:recent_alerts]
        return {
            "watch_code": watch.code,
            "status": watch.get_status_display(),
            "criteria": watch.criteria_display(),
            "expires_on": WatchService._format_date(watch.expires_at),
            "alerts": [
                {
                    "item": str(alert.stock_item),
                    "category": alert.stock_item.get_category_display(),
                    "specs": alert.stock_item.specs_display(),
                    "price_when_matched": WatchService._format_naira(alert.price_at_match),
                    "current_price": WatchService._format_naira(alert.stock_item.price),
                    "still_in_stock": alert.stock_item.in_stock,
                    "matched_on": WatchService._format_date(alert.created_at),
                    "email_status": alert.get_status_display(),
                }
                for alert in alerts
            ],
        }

    # Validation

    @staticmethod
    def _clean_email(email: str) -> str:
        """
        Strips spaces and checks the address with Django's email validator.
        Raises WatchError with a message the agent can pass on, so the
        customer is asked to correct it in chat.
        """
        email = (email or "").strip()
        try:
            validate_email(email)
        except ValidationError:
            raise WatchError("That email address doesn't look right. Please check it and try again.")
        return email

    @staticmethod
    def _clean_category(category: str | None) -> str:
        """
        Turns whatever the agent passes for the device type into one of the
        stored values: "phone", "laptop", or "" for any kind.

        The agent writes this argument from what the customer typed, so it
        can arrive as "Laptop", "phones" or "LAPTOPS". Spaces are stripped,
        the text is lower-cased and a trailing "s" is dropped, so all of
        those become a valid value instead of an error. "any" and "all" are
        read as no preference, the same as leaving it empty.

        Anything else (say "tablet") raises WatchError, because quietly
        ignoring it would search or watch every kind of device while the
        customer thinks they asked for one. The message names what Slot does
        sell, so the agent can tell the customer.
        """
        value = (category or "").strip().lower()
        if value in ("", "any", "all"):
            return ""
        if value.endswith("s"):
            value = value[:-1]
        if value not in Category.values:
            raise WatchError("We only stock phones and laptops. Please choose one of those, or any device.")
        return value

    @staticmethod
    def _clean_minimum(value: int | None, label: str) -> int | None:
        """
        Normalises a minimum RAM or storage value. None or 0 both mean "any",
        so both are stored as None, which is what matching treats as "no
        minimum". A negative number can only be a mistake, so it is sent
        back to the customer instead of being silently ignored.
        """
        if value is None or value == 0:
            return None
        if value < 0:
            raise WatchError(f"The minimum {label} can't be negative.")
        return value

    @staticmethod
    def _normalise_code(code: str) -> str:
        """
        Cleans a watch code the way people actually type it in chat: spaces
        and dashes are removed and letters are upper-cased, so 'k7mq 2xpa'
        and 'K7MQ-2XPA' both become 'K7MQ2XPA'. Codes are stored upper-case.
        """
        return re.sub(r"[\s-]", "", code or "").upper()

    # Stock

    @staticmethod
    def search_stock(
        *,
        category: str = "",
        brand: str = "",
        min_ram_gb: int | None = None,
        min_storage_gb: int | None = None,
        max_price: Decimal | None = None,
        limit: int = SEARCH_RESULT_LIMIT,
    ) -> list[StockItem]:
        """
        In-stock items meeting the criteria, cheapest first, at most `limit`
        of them. A blank or missing criterion means "any". "In stock" means
        the item is active (not hidden in admin) and its quantity is above
        zero.

        The category goes through _clean_category, so an unknown kind of
        device raises WatchError here too, which the search_stock tool
        passes back to the agent.
        """
        category = WatchService._clean_category(category)
        items = StockItem.objects.filter(is_active=True, quantity__gt=0)
        if category:
            items = items.filter(category=category)
        if brand and brand.strip():
            items = items.filter(brand__iexact=brand.strip())
        if min_ram_gb:
            items = items.filter(ram_gb__gte=min_ram_gb)
        if min_storage_gb:
            items = items.filter(storage_gb__gte=min_storage_gb)
        if max_price is not None:
            items = items.filter(price__lte=max_price)
        return list(items.order_by("price")[:limit])

    # Watches

    @staticmethod
    def create_watch(
        *,
        email: str,
        max_price: Decimal,
        category: str = "",
        brand: str = "",
        min_ram_gb: int | None = None,
        min_storage_gb: int | None = None,
    ) -> tuple[Watch, list[StockItem]]:
        """
        Validates the request, creates the watch, sends the confirmation
        email (with the code and a cancel link) in the background, and
        returns the watch plus the items that already match.

        Items that already match are returned for the agent to show in chat
        and are not emailed now, because the customer is looking at them in
        the conversation. Alerts are only created by matching when a stock
        item is saved (watches/signals.py).

        If the confirmation email fails, the watch still exists and the
        customer already has the code in chat, so the failure is only logged
        (see _send_confirmation) and the watch is not rolled back.
        """
        email = WatchService._clean_email(email)
        if max_price is None or max_price <= 0:
            raise WatchError("Please give a maximum price in naira, above zero.")
        category = WatchService._clean_category(category)
        min_ram_gb = WatchService._clean_minimum(min_ram_gb, "RAM")
        min_storage_gb = WatchService._clean_minimum(min_storage_gb, "storage")

        # The cap counts only active, unexpired watches, so cancelled or
        # expired ones free up a slot.
        if Watch.objects.active().filter(email__iexact=email).count() >= MAX_ACTIVE_WATCHES_PER_EMAIL:
            raise WatchError(
                f"This email already has {MAX_ACTIVE_WATCHES_PER_EMAIL} active watches. "
                "Cancel one before adding another."
            )

        watch = Watch.objects.create(
            email=email,
            category=category,
            brand=(brand or "").strip(),
            min_ram_gb=min_ram_gb,
            min_storage_gb=min_storage_gb,
            max_price=max_price,
        )
        WatchService._send_confirmation(watch)

        current_matches = WatchService.search_stock(
            category=watch.category,
            brand=watch.brand,
            min_ram_gb=watch.min_ram_gb,
            min_storage_gb=watch.min_storage_gb,
            max_price=watch.max_price,
        )
        return watch, current_matches

    @staticmethod
    def get_watch(code: str, email: str) -> Watch | None:
        """
        Returns the watch only if the code AND the email both match, else
        None. Both are required because Chord gives the tools no customer
        identity (see chord/mcp_probe.py), so knowing the code and the email
        it was created with is what proves the watch is yours.

        The result is None in every failure case (blank input, unknown code,
        right code with the wrong email), so callers can't reveal which part
        was wrong.

        A watch past its expiry time is marked EXPIRED here, so a check in
        chat is accurate even if the worker hasn't run since it lapsed.
        """
        code = WatchService._normalise_code(code)
        email = (email or "").strip()
        if not code or not email:
            return None

        watch = Watch.objects.filter(code=code, email__iexact=email).first()
        if watch and watch.status == Watch.Status.ACTIVE and watch.expires_at <= timezone.now():
            watch.status = Watch.Status.EXPIRED
            watch.save(update_fields=["status"])
        return watch

    @staticmethod
    def _send_confirmation(watch: Watch) -> None:
        """
        Emails the new watch's details, code and cancel link in the
        background. The email gives the customer a copy of the code outside
        the chat, which they need with their email to check or cancel later.
        """
        context = {
            "watch_code": watch.code,
            "criteria": watch.criteria_display(),
            "max_price": WatchService._format_naira(watch.max_price),
            "expires_on": WatchService._format_date(watch.expires_at),
            "cancel_url": WatchService._build_cancel_url(watch),
        }

        def on_result(success: bool, message_id: str | None, error: str) -> None:
            # A failed confirmation is not retried: the watch exists either
            # way and the customer already has the code in chat. It is logged
            # so the failure can be seen and looked into.
            if not success:
                logger.warning("Confirmation email for watch %s failed: %s", watch.code, error)

        EmailService.send(WATCH_CONFIRMATION, watch.email, context, on_result=on_result)
    
    # Worker

    @staticmethod
    def expire_lapsed_watches() -> int:
        """
        Marks active watches whose expiry time has passed as EXPIRED, and
        returns how many. Matching and the retry query already ignore
        lapsed watches by checking the date themselves, so this is mainly
        about keeping the stored status accurate. Without it, admin's status
        column and filter would keep showing lapsed watches as Active.
        """
        return Watch.objects.filter(
            status=Watch.Status.ACTIVE,
            expires_at__lte=timezone.now(),
        ).update(status=Watch.Status.EXPIRED)

    @staticmethod
    def _retryable_alerts():
        """
        Alerts the worker should try to send again: FAILED ones, plus
        PENDING ones not updated for STALE_PENDING_MINUTES (their background
        thread died before recording a result).

        Each must still be worth sending: under the attempt cap, the watch
        still active and not expired, and the item still in stock at a price
        within the watch's budget. If the price has risen above the budget
        since the match, the email would be wrong, so it is skipped.
        """
        now = timezone.now()
        stale_before = now - timedelta(minutes=STALE_PENDING_MINUTES)
        return (
            Alert.objects
            .filter(Q(status=Alert.Status.FAILED) | Q(status=Alert.Status.PENDING, updated_at__lt=stale_before))
            .filter(attempts__lt=MAX_ALERT_ATTEMPTS)
            .filter(watch__status=Watch.Status.ACTIVE, watch__expires_at__gt=now)
            .filter(stock_item__is_active=True, stock_item__quantity__gt=0)
            .filter(stock_item__price__lte=F("watch__max_price"))
            .select_related("watch", "stock_item")
        )

    @staticmethod
    def retry_failed_alerts() -> tuple[int, int]:
        """
        Resends retryable alerts one at a time, in this thread, and returns
        (attempted, sent).

        Each alert is claimed before it is sent. The claim is a conditional
        UPDATE that only matches if the alert still has the status and
        attempt count we just read. If two workers run at once (for example
        the Railway cron and someone's local loop against the same
        database), both may read the same alert, but only one UPDATE can
        match, because the first one changes the attempt count. The other
        gets 0 rows back and skips it. This works on any database, with no
        row locks needed.

        The claim also counts the attempt, sets PENDING and updated_at (so
        the alert doesn't look stale while it is being sent), and refreshes
        the price, so the email shows today's price rather than the one at
        the original match.
        """
        attempted = sent = 0
        for alert in WatchService._retryable_alerts():
            claimed = Alert.objects.filter(
                pk=alert.pk,
                status=alert.status,
                attempts=alert.attempts,
            ).update(
                status=Alert.Status.PENDING,
                attempts=F("attempts") + 1,
                price_at_match=alert.stock_item.price,
                updated_at=timezone.now(),
            )
            if not claimed:
                # Another worker claimed it first.
                continue

            # The UPDATE changed the row, not this in-memory object, so the
            # new price is copied over for the email that is built from it.
            alert.price_at_match = alert.stock_item.price
            attempted += 1
            if WatchService._deliver_alert(alert, synchronous=True):
                sent += 1
        return attempted, sent

    @staticmethod
    def run_maintenance() -> dict:
        """
        One pass of the worker, returning counts for the command to print.
        Expiry runs first so that watches which have just lapsed are marked
        EXPIRED before the retry step looks for alerts, so their alerts are
        not retried. (The retry query also checks the expiry date itself, so
        the order is a second guard rather than the only one.)
        """
        expired = WatchService.expire_lapsed_watches()
        attempted, sent = WatchService.retry_failed_alerts()
        return {"expired": expired, "retried": attempted, "sent": sent}
