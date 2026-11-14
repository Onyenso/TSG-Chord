from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from watches.models import StockItem
from watches.services import WatchService


@receiver(post_save, sender=StockItem)
def match_watches_on_stock_save(sender, instance, raw=False, **kwargs):
    """
    Runs watch matching whenever a StockItem is saved: new stock, a price
    change or a restock. This is what makes alerts near-instant. The
    customer is emailed within seconds of the change in admin instead of
    waiting for a scheduled job.

    Matching is deferred with transaction.on_commit until the save is
    actually committed. Otherwise the background email thread could read or
    act on a change that is later rolled back and email a customer about a
    price that never really existed.

    `raw` is True when Django is loading fixtures (loaddata). Fixture rows
    are saved exactly as stored, and loading demo data should not email
    anyone, so matching is skipped.
    """
    if raw:
        return
    
    item_id = instance.pk
    transaction.on_commit(lambda: WatchService.match_stock_item(item_id))
