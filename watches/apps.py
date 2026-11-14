from django.apps import AppConfig


class WatchesConfig(AppConfig):
    name = 'watches'

    def ready(self):
        # Importing the signals module is what registers its post_save
        # receiver, which runs watch matching whenever a StockItem is saved.
        # It is imported here, once Django has loaded every app, because
        # signals.py imports models and services that need the app registry
        # to be ready. Nothing from the module is used by name, hence noqa.
        from watches import signals  # noqa: F401
