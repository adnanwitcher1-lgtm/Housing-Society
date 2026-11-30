import hashlib
import hmac
import json
import os
import threading

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from . import whatsapp


def _valid_signature(request):
    secret = os.environ.get("WHATSAPP_APP_SECRET", "")
    if not secret:  # signature check is optional until the app secret is configured
        return True
    expected = "sha256=" + hmac.new(secret.encode(), request.body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, request.headers.get("X-Hub-Signature-256", ""))


@csrf_exempt
def whatsapp_webhook(request):
    # 1. Meta webhook verification (GET)
    if request.method == "GET":
        verify_token = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
        if not verify_token:
            return HttpResponse("Forbidden", status=403)
        if request.GET.get("hub.mode") == "subscribe" and request.GET.get("hub.verify_token") == verify_token:
            return HttpResponse(request.GET.get("hub.challenge"), status=200)
        return HttpResponse("Forbidden", status=403)

    # 2. Incoming messages (POST): answer Meta at once, process in the background
    if request.method == "POST":
        if not _valid_signature(request):
            return HttpResponse("Invalid signature", status=403)
        try:
            payload = json.loads(request.body.decode("utf-8"))
        except ValueError:
            return HttpResponse("Bad request", status=400)
        threading.Thread(target=whatsapp.handle_payload, args=(payload,), daemon=True).start()
        return JsonResponse({"status": "ok"}, status=200)

    return HttpResponse("Method not allowed", status=405)