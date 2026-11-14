from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from watches.models import Watch
from watches.services import WatchService


@csrf_exempt  # authorised by the signed token, not a session cookie
@require_http_methods(["GET", "POST"])
def cancel_watch_view(request, token):
    """
    "Cancel this watch" link in every watch email opens this page. It
    lets a customer cancel without a login, because the signed token in the
    URL proves which watch the link was sent for.
    """
    watch = WatchService.read_cancel_token(token)

    if watch is None:
        return render(request, "watches/cancel_watch.html", {"state": "invalid"}, status=404)
    
    if request.method == "POST":
        WatchService.cancel_watch(watch)
        return render(request, "watches/cancel_watch.html", {"state": "cancelled", "watch": watch})

    state = "confirm" if watch.status == Watch.Status.ACTIVE else "inactive"
    return render(request, "watches/cancel_watch.html", {"state": state, "watch": watch})
