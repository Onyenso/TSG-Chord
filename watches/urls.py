from django.urls import path

from watches.views import cancel_watch_view


# The namespace lets code build this URL with reverse("watches:cancel", ...)
# instead of hard-coding the path. WatchService._build_cancel_url does that.
app_name = "watches"

urlpatterns = [
    path("cancel/<str:token>/", cancel_watch_view, name="cancel"),
]
