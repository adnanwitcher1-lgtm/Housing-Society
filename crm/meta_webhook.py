import hashlib
import hmac
import json
import os
import threading

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from . import leads_ads


def _spawn(func, *args):
    threading.Thread(target=func, args=args, daemon=True).start()


def _valid_signature(request):
    secret = os.environ.get("META_APP_SECRET") or os.environ.get("WHATSAPP_APP_SECRET", "")
    if not secret:   # optional until the app secret is configured; set it before going live
        return True
    expected = "sha256=" + hmac.new(secret.encode(), request.body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, request.headers.get("X-Hub-Signature-256", ""))


@csrf_exempt
def meta_webhook(request):
    if request.method == "GET":
        token = os.environ.get("META_VERIFY_TOKEN", "")
        if token and request.GET.get("hub.mode") == "subscribe" and request.GET.get("hub.verify_token") == token:
            return HttpResponse(request.GET.get("hub.challenge"), status=200)
        return HttpResponse("Forbidden", status=403)

    if request.method == "POST":
        if not _valid_signature(request):
            return HttpResponse("Invalid signature", status=403)
        try:
            payload = json.loads(request.body.decode("utf-8"))
        except ValueError:
            return HttpResponse("Bad request", status=400)
        _spawn(leads_ads.handle_payload, payload)
        return JsonResponse({"status": "ok"}, status=200)

    return HttpResponse("Method not allowed", status=405)