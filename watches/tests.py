"""
Tests for the watch rules in WatchService.

Mail is forced onto the console backend and the cached backend is cleared,
so a machine whose .env says brevo still cannot send a real email. Matching
patches send_alert: match_stock_item otherwise starts a background thread.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock, patch

from django.db.models import F
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

import notifications.email_backends.factory as email_factory
from notifications.dispatch import MAX_ATTEMPTS as DISPATCH_MAX_ATTEMPTS, EmailDispatcher
from watches.models import Alert, Category, StockItem, Watch
from watches.services import (
    MAX_ACTIVE_WATCHES_PER_EMAIL,
    MAX_ALERT_ATTEMPTS,
    STALE_PENDING_MINUTES,
    WatchError,
    WatchService,
)
from watches.signals import match_watches_on_stock_save


@override_settings(EMAIL_BACKEND_NAME="console")
class WatchServiceTests(TestCase):
    """The watch rules a customer can hit: create, search, identity, cancel, matching, and the worker."""

    def setUp(self):
        """
        Drops any backend already built from .env and builds the console one
        while the override is in effect. The cache is process-wide, so a
        later send, including one on another thread, reuses it.
        """
        email_factory._backend_instance = None
        email_factory.get_active_backend()

    def make_item(self, **overrides) -> StockItem:
        """An in-stock laptop. Pass fields to change the price, category, or availability."""
        fields = {
            "category": Category.LAPTOP,
            "brand": "Lenovo",
            "model_name": "ThinkPad",
            "ram_gb": 16,
            "storage_gb": 512,
            "price": Decimal("500000"),
            "quantity": 1,
            "is_active": True,
        }
        fields.update(overrides)
        return StockItem.objects.create(**fields)

    def make_watch(self, **overrides) -> Watch:
        """An active laptop watch that the default item satisfies."""
        fields = {
            "email": "ada@example.com",
            "category": Category.LAPTOP,
            "brand": "Lenovo",
            "max_price": Decimal("650000"),
        }
        fields.update(overrides)
        return Watch.objects.create(**fields)

    def test_create_watch_returns_current_stock_and_creates_no_alert(self):
        """Devices already in stock are returned for the chat, and no Alert is created for them."""
        cheap = self.make_item(model_name="Cheap", price=Decimal("400000"))
        self.make_item(model_name="Over budget", price=Decimal("900000"))
        self.make_item(model_name="Phone", category=Category.PHONE, price=Decimal("100000"))

        # Confirmation email is dispatched on a thread. Swallow it so the
        # test does not depend on that thread finishing.
        with patch.object(EmailDispatcher, "dispatch"):
            watch, matches = WatchService.create_watch(
                email=" ada@example.com ",
                max_price=Decimal("650000"),
                category="laptop",
                brand="Lenovo",
            )

        self.assertEqual(watch.email, "ada@example.com")
        self.assertEqual([item.pk for item in matches], [cheap.pk])
        self.assertEqual(Alert.objects.count(), 0)

    def test_create_watch_rejects_bad_input_and_a_sixth_watch(self):
        """A bad email, a price that is not above zero, an unknown category, or a sixth active watch is refused."""
        with self.assertRaises(WatchError):
            WatchService.create_watch(email="not-an-email", max_price=Decimal("1000"))
        with self.assertRaises(WatchError):
            WatchService.create_watch(email="ada@example.com", max_price=Decimal("0"))
        with self.assertRaises(WatchError):
            WatchService.create_watch(email="ada@example.com", max_price=Decimal("1000"), category="tablet")

        for _ in range(MAX_ACTIVE_WATCHES_PER_EMAIL):
            self.make_watch(email="full@example.com")
        with self.assertRaises(WatchError):
            WatchService.create_watch(email="full@example.com", max_price=Decimal("1000"))
        self.assertEqual(Watch.objects.filter(email="full@example.com").count(), MAX_ACTIVE_WATCHES_PER_EMAIL)

    def test_search_stock_returns_in_stock_matches_cheapest_first(self):
        """Search returns active in-stock devices, cheapest first, and leaves out other categories, hidden, and sold-out items."""
        mid = self.make_item(model_name="Mid", price=Decimal("300000"))
        cheap = self.make_item(model_name="Cheap", price=Decimal("200000"))
        dear = self.make_item(model_name="Dear", price=Decimal("400000"))
        self.make_item(model_name="Phone", category=Category.PHONE, price=Decimal("100000"))
        self.make_item(model_name="Hidden", price=Decimal("50000"), is_active=False)
        self.make_item(model_name="Sold", price=Decimal("50000"), quantity=0)

        found = WatchService.search_stock(category="laptop")

        self.assertEqual([item.pk for item in found], [cheap.pk, mid.pk, dear.pk])

    def test_get_watch_requires_code_and_email(self):
        """The code and the email must both match. A wrong email is indistinguishable from an unknown code."""
        watch = self.make_watch(email="Ada@example.com")

        self.assertIsNone(WatchService.get_watch("", watch.email))
        self.assertIsNone(WatchService.get_watch(watch.code, ""))
        self.assertIsNone(WatchService.get_watch(watch.code, "other@example.com"))
        self.assertIsNone(WatchService.get_watch("NOPE1234", watch.email))

        spaced = f"{watch.code[:4].lower()} {watch.code[4:]}"
        dashed = f"{watch.code[:4]}-{watch.code[4:]}"
        self.assertEqual(WatchService.get_watch(spaced, "ada@example.com").pk, watch.pk)
        self.assertEqual(WatchService.get_watch(dashed, "ADA@example.com").pk, watch.pk)

    def test_get_watch_expires_a_lapsed_watch(self):
        """Checking a watch whose time has passed marks it expired, even if the worker has not run."""
        watch = self.make_watch()
        Watch.objects.filter(pk=watch.pk).update(expires_at=timezone.now() - timedelta(days=1))

        found = WatchService.get_watch(watch.code, watch.email)

        found.refresh_from_db()
        self.assertEqual(found.status, Watch.Status.EXPIRED)

    def test_cancel_watch_cancels_once(self):
        """The first cancel succeeds. Cancelling again changes nothing and returns False."""
        watch = self.make_watch()

        self.assertTrue(WatchService.cancel_watch(watch))
        watch.refresh_from_db()
        self.assertEqual(watch.status, Watch.Status.CANCELLED)
        self.assertIsNotNone(watch.cancelled_at)
        self.assertFalse(WatchService.cancel_watch(watch))

    def test_cancel_link_rejects_a_bad_token_and_cancels_on_post(self):
        """A forged cancel link is a 404. Posting a valid one cancels the watch."""
        watch = self.make_watch()

        bad = self.client.get("/watches/cancel/not-a-token/")
        self.assertEqual(bad.status_code, 404)

        url = reverse("watches:cancel", args=[WatchService._make_cancel_token(watch)])
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        watch.refresh_from_db()
        self.assertEqual(watch.status, Watch.Status.CANCELLED)

    def test_match_stock_item_alerts_only_a_fitting_watch_once(self):
        """One fitting watch gets one Alert and one send. Price, category, and brand misses get none, and a second save does not add another."""
        item = self.make_item()
        fitting = self.make_watch()
        self.make_watch(email="price@example.com", max_price=Decimal("100000"))
        self.make_watch(email="phone@example.com", category=Category.PHONE)
        self.make_watch(email="brand@example.com", brand="Apple")

        with patch.object(WatchService, "send_alert") as send_alert:
            first = WatchService.match_stock_item(item.pk)
            second = WatchService.match_stock_item(item.pk)

        self.assertEqual([alert.watch_id for alert in first], [fitting.pk])
        self.assertEqual(first[0].price_at_match, item.price)
        self.assertEqual(second, [])
        self.assertEqual(Alert.objects.filter(stock_item=item).count(), 1)
        send_alert.assert_called_once_with(first[0])

    def test_match_stock_item_ignores_unavailable_items(self):
        """A hidden item, a sold-out item, and a missing id match nothing and send nothing."""
        hidden = self.make_item(model_name="Hidden", is_active=False)
        sold = self.make_item(model_name="Sold", quantity=0)
        self.make_watch()

        with patch.object(WatchService, "send_alert") as send_alert:
            self.assertEqual(WatchService.match_stock_item(hidden.pk), [])
            self.assertEqual(WatchService.match_stock_item(sold.pk), [])
            self.assertEqual(WatchService.match_stock_item(hidden.pk + sold.pk + 1), [])

        send_alert.assert_not_called()
        self.assertEqual(Alert.objects.count(), 0)

    def test_saving_stock_matches_after_commit(self):
        """Saving a stock item runs matching once the save has committed."""
        self.make_watch()

        with patch.object(WatchService, "send_alert") as send_alert:
            with self.captureOnCommitCallbacks(execute=True):
                item = self.make_item()

        self.assertEqual(Alert.objects.filter(stock_item=item).count(), 1)
        send_alert.assert_called_once()

    def test_fixture_save_does_not_match(self):
        """A raw save, which is how fixtures are loaded, does not schedule matching."""
        self.make_watch()
        item = self.make_item()

        with patch.object(WatchService, "send_alert") as send_alert:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                match_watches_on_stock_save(sender=StockItem, instance=item, raw=True)

        self.assertEqual(callbacks, [])
        self.assertEqual(Alert.objects.count(), 0)
        send_alert.assert_not_called()

    def test_expire_lapsed_watches_expires_only_active_ones_past_their_date(self):
        """A lapsed active watch is marked expired. A current watch and an already cancelled one are left alone."""
        lapsed = self.make_watch(email="lapsed@example.com")
        current = self.make_watch(email="current@example.com")
        cancelled = self.make_watch(email="cancelled@example.com", status=Watch.Status.CANCELLED)
        past = timezone.now() - timedelta(days=1)
        Watch.objects.filter(pk__in=[lapsed.pk, cancelled.pk]).update(expires_at=past)

        expired = WatchService.expire_lapsed_watches()

        self.assertEqual(expired, 1)
        lapsed.refresh_from_db()
        current.refresh_from_db()
        cancelled.refresh_from_db()
        self.assertEqual(lapsed.status, Watch.Status.EXPIRED)
        self.assertEqual(current.status, Watch.Status.ACTIVE)
        self.assertEqual(cancelled.status, Watch.Status.CANCELLED)

    def test_retry_failed_alerts_resends_one_and_skips_the_rest(self):
        """
        A failed alert still worth sending is sent and its attempt count goes up.
        One already at the attempt cap, one whose price is now over the budget,
        and one whose item is sold out are left failed.
        """
        item = self.make_item(price=Decimal("400000"))
        watch = self.make_watch(max_price=Decimal("650000"))
        failed = Alert.objects.create(
            watch=watch,
            stock_item=item,
            price_at_match=Decimal("450000"),
            status=Alert.Status.FAILED,
            attempts=1,
        )
        capped_item = self.make_item(model_name="Capped")
        capped = Alert.objects.create(
            watch=self.make_watch(email="cap@example.com"),
            stock_item=capped_item,
            price_at_match=capped_item.price,
            status=Alert.Status.FAILED,
            attempts=MAX_ALERT_ATTEMPTS,
        )
        pricey_item = self.make_item(model_name="Pricey", price=Decimal("900000"))
        pricey = Alert.objects.create(
            watch=self.make_watch(email="price@example.com", max_price=Decimal("500000")),
            stock_item=pricey_item,
            price_at_match=Decimal("400000"),
            status=Alert.Status.FAILED,
            attempts=1,
        )
        sold_item = self.make_item(model_name="Sold", quantity=0)
        sold = Alert.objects.create(
            watch=self.make_watch(email="sold@example.com"),
            stock_item=sold_item,
            price_at_match=sold_item.price,
            status=Alert.Status.FAILED,
            attempts=1,
        )

        attempted, sent = WatchService.retry_failed_alerts()

        self.assertEqual((attempted, sent), (1, 1))
        failed.refresh_from_db()
        self.assertEqual(failed.status, Alert.Status.SENT)
        self.assertEqual(failed.attempts, 2)
        self.assertEqual(failed.price_at_match, item.price)
        for skipped in (capped, pricey, sold):
            skipped.refresh_from_db()
            self.assertEqual(skipped.status, Alert.Status.FAILED)
            self.assertIsNone(skipped.sent_at)

    def test_cancel_link_get_asks_first_and_says_when_a_watch_is_no_longer_active(self):
        """
        Opening the link only asks for confirmation and changes nothing, so
        an email scanner that follows links can't cancel a watch. Once the
        watch is cancelled, the same link says so instead of asking again.
        """
        watch = self.make_watch()
        url = reverse("watches:cancel", args=[WatchService._make_cancel_token(watch)])

        confirm = self.client.get(url)
        self.assertEqual(confirm.status_code, 200)
        self.assertEqual(confirm.context["state"], "confirm")
        watch.refresh_from_db()
        self.assertEqual(watch.status, Watch.Status.ACTIVE)

        WatchService.cancel_watch(watch)
        inactive = self.client.get(url)
        self.assertEqual(inactive.status_code, 200)
        self.assertEqual(inactive.context["state"], "inactive")
        self.assertContains(inactive, "is already cancelled")

    def test_search_stock_reads_category_the_way_the_agent_writes_it(self):
        """"Laptops" means laptop, "any" means no filter, and a kind of device we don't sell is refused."""
        laptop = self.make_item(model_name="Laptop", price=Decimal("300000"))
        phone = self.make_item(model_name="Phone", category=Category.PHONE, price=Decimal("100000"))

        self.assertEqual([item.pk for item in WatchService.search_stock(category="Laptops")], [laptop.pk])
        self.assertEqual([item.pk for item in WatchService.search_stock(category=" any ")], [phone.pk, laptop.pk])
        with self.assertRaises(WatchError):
            WatchService.search_stock(category="tablet")

    def test_failed_send_marks_the_alert_failed_with_the_error(self):
        """
        When every try fails, the alert ends FAILED with the last error
        saved, which is what the worker looks for to retry it. The pauses
        between tries are patched out so the test doesn't wait 6 seconds.
        """
        alert = Alert.objects.create(
            watch=self.make_watch(),
            stock_item=self.make_item(),
            price_at_match=Decimal("500000"),
        )
        broken_backend = Mock()
        broken_backend.send.side_effect = RuntimeError("Brevo is down")

        with patch.object(email_factory, "_backend_instance", broken_backend), \
                patch("notifications.dispatch.time.sleep"):
            sent = WatchService.send_alert(alert, synchronous=True)

        self.assertFalse(sent)
        self.assertEqual(broken_backend.send.call_count, DISPATCH_MAX_ATTEMPTS)
        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.Status.FAILED)
        self.assertEqual(alert.attempts, 1)
        self.assertEqual(alert.last_error, "RuntimeError: Brevo is down")
        self.assertIsNone(alert.sent_at)

    def test_retry_resends_a_stuck_pending_alert_but_not_one_still_sending(self):
        """
        A PENDING alert untouched for more than STALE_PENDING_MINUTES lost
        its thread, so the worker sends it. One updated a moment ago may
        still be sending, so it is left alone, or the customer could get
        the same email twice.
        """
        stuck = Alert.objects.create(
            watch=self.make_watch(email="stuck@example.com"),
            stock_item=self.make_item(model_name="Stuck"),
            price_at_match=Decimal("500000"),
            attempts=1,
        )
        sending = Alert.objects.create(
            watch=self.make_watch(email="sending@example.com"),
            stock_item=self.make_item(model_name="Sending"),
            price_at_match=Decimal("500000"),
            attempts=1,
        )
        # update() skips auto_now, so this is how updated_at is moved into the past.
        long_ago = timezone.now() - timedelta(minutes=STALE_PENDING_MINUTES + 1)
        Alert.objects.filter(pk=stuck.pk).update(updated_at=long_ago)

        attempted, sent = WatchService.retry_failed_alerts()

        self.assertEqual((attempted, sent), (1, 1))
        stuck.refresh_from_db()
        sending.refresh_from_db()
        self.assertEqual(stuck.status, Alert.Status.SENT)
        self.assertEqual(stuck.attempts, 2)
        self.assertEqual(sending.status, Alert.Status.PENDING)
        self.assertEqual(sending.attempts, 1)

    def test_retry_skips_an_alert_another_worker_claimed_first(self):
        """
        Two workers can read the same failed alert. Here the other worker
        claims it (bumping the attempt count) after this one has read it, so
        this worker's claim matches no row and it sends nothing.
        """
        alert = Alert.objects.create(
            watch=self.make_watch(),
            stock_item=self.make_item(),
            price_at_match=Decimal("500000"),
            status=Alert.Status.FAILED,
            attempts=1,
        )
        read_by_this_worker = list(WatchService._retryable_alerts())
        Alert.objects.filter(pk=alert.pk).update(
            status=Alert.Status.PENDING,
            attempts=F("attempts") + 1,
            updated_at=timezone.now(),
        )

        with patch.object(WatchService, "_retryable_alerts", return_value=read_by_this_worker), \
                patch.object(WatchService, "_deliver_alert") as deliver:
            attempted, sent = WatchService.retry_failed_alerts()

        self.assertEqual((attempted, sent), (0, 0))
        deliver.assert_not_called()
        alert.refresh_from_db()
        self.assertEqual(alert.attempts, 2)
