import io
import json
import os
from unittest import mock

import requests
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from crm import integrations, whatsapp
from crm.models import Lead
from society.models import Society

User = get_user_model()
NAMES = ("GEMINI_API_KEY", "WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_BUSINESS_ACCOUNT_ID",
         "WHATSAPP_VERIFY_TOKEN", "WHATSAPP_APP_SECRET", "WHATSAPP_TEMPLATE_NAME", "META_VERIFY_TOKEN",
         "META_PAGE_TOKEN", "META_APP_SECRET", "SMS_GATEWAY_URL", "EMAIL_HOST", "PUBLIC_BASE_URL")
BLANK = {name: "" for name in NAMES}
FULL = {**BLANK, "GEMINI_API_KEY": "gem-SECRET", "WHATSAPP_TOKEN": "wa-SECRET", "WHATSAPP_PHONE_NUMBER_ID": "PHONE1",
        "WHATSAPP_BUSINESS_ACCOUNT_ID": "WABA1", "WHATSAPP_VERIFY_TOKEN": "verify-me", "WHATSAPP_APP_SECRET": "app-SECRET",
        "WHATSAPP_TEMPLATE_NAME": "society_notice", "META_VERIFY_TOKEN": "mv", "META_PAGE_TOKEN": "page-SECRET",
        "META_APP_SECRET": "ms", "SMS_GATEWAY_URL": "https://sms.example.com/send", "EMAIL_HOST": "smtp.example.com",
        "PUBLIC_BASE_URL": "https://erp.example.com"}


def resp(status=200, data=None, text=""):
    return mock.Mock(ok=status < 400, status_code=status, text=text, json=lambda: data if data is not None else {})


def healthy(url, **kwargs):
    if "generativelanguage" in url:
        return resp()
    if url.endswith("/PHONE1"):
        return resp(data={"display_phone_number": "+92 300 1234567", "verified_name": "Green Valley"})
    if "subscribed_apps" in url:
        return resp(data={"data": [{"id": "1"}]})
    if url.endswith("/me"):
        return resp(data={"id": "9", "name": "Green Valley Page"})
    if "/webhooks/whatsapp/" in url:
        return resp(text="424242")
    raise AssertionError(f"unexpected request: {url}")


def results(side_effect=healthy):
    with mock.patch("crm.integrations.requests.get", side_effect=side_effect):
        return {r["name"]: r for r in integrations.live_checks()}


@mock.patch.dict(os.environ, FULL)
class LiveCheckTests(TestCase):
    def test_everything_healthy(self):
        found = results()
        self.assertEqual(found["Gemini AI"]["message"], "Google accepted the API key.")
        self.assertIn("+92 300 1234567", found["WhatsApp number"]["message"])
        self.assertEqual(found["WhatsApp webhook subscription"]["status"], "ok")
        self.assertIn("Green Valley Page", found["Facebook page (lead ads)"]["message"])
        self.assertIn("answers Meta's verification request", found["Public HTTPS address"]["message"])
        self.assertEqual(found["Email"]["status"], "ok" if "smtp" in integrations.settings.EMAIL_BACKEND else "warn")
        self.assertEqual(found["SMS gateway"]["status"], "warn")                # the gateway is set but NOTIFY_SMS is off
        for name in ("Gemini AI", "WhatsApp number", "Facebook page (lead ads)", "Public HTTPS address"):
            self.assertEqual(found[name]["status"], "ok", name)

    def test_the_usual_failures_are_explained(self):
        def broken(url, **kwargs):
            if "generativelanguage" in url:
                return resp(403)
            if url.endswith("/PHONE1"):
                return resp(400, {"error": {"code": 190, "message": "Error validating access token"}})
            if "subscribed_apps" in url:
                return resp(200, {"data": []})
            if "/webhooks/whatsapp/" in url:
                return resp(403)
            return healthy(url, **kwargs)

        found = results(broken)
        self.assertIn("HTTP 403", found["Gemini AI"]["message"])
        self.assertEqual(found["WhatsApp number"]["status"], "fail")
        self.assertIn("expired", found["WhatsApp number"]["message"])
        self.assertEqual(found["WhatsApp webhook subscription"]["status"], "warn")
        self.assertIn("verify token does not match", found["Public HTTPS address"]["message"])

    def test_connection_errors_never_leak_secrets(self):
        boom = requests.ConnectionError("HTTPSConnectionPool: /me?access_token=TOPSECRET")
        found = results(boom)
        for name in ("Gemini AI", "WhatsApp number", "WhatsApp webhook subscription", "Facebook page (lead ads)",
                     "Public HTTPS address"):
            self.assertEqual(found[name]["status"], "fail", name)
            self.assertIn("ConnectionError", found[name]["message"])
        text = json.dumps(list(found.values()))
        for secret in ("TOPSECRET", "wa-SECRET", "gem-SECRET", "page-SECRET", "verify-me"):
            self.assertNotIn(secret, text)

    @mock.patch.dict(os.environ, {"PUBLIC_BASE_URL": "http://erp.example.com"})
    def test_a_plain_http_address_is_refused(self):
        self.assertIn("https", results()["Public HTTPS address"]["message"])


class ConfigAndCommandTests(TestCase):
    @mock.patch.dict(os.environ, BLANK)
    def test_config_status(self):
        by_name = {i["name"]: i for i in integrations.config_status()}
        self.assertTrue(all(i["status"] == "missing" for i in by_name.values()))
        required = {n for n, i in by_name.items() if i["required"]}
        self.assertEqual(required, {"GEMINI_API_KEY", "WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID",
                                    "WHATSAPP_BUSINESS_ACCOUNT_ID", "WHATSAPP_VERIFY_TOKEN", "PUBLIC_BASE_URL"})
        with override_settings(NOTIFY_SMS=True):
            self.assertTrue({i["name"]: i for i in integrations.config_status()}["SMS_GATEWAY_URL"]["required"])
        with mock.patch.dict(os.environ, FULL):
            self.assertTrue(all(i["status"] == "ok" for i in integrations.config_status()))
        with mock.patch.dict(os.environ, {"PUBLIC_BASE_URL": ""}):
            self.assertEqual(integrations.webhook_urls()["WhatsApp"], "https://YOUR-DOMAIN/webhooks/whatsapp/")

    def test_offline_and_strict_modes(self):
        with mock.patch.dict(os.environ, BLANK), mock.patch("crm.integrations.requests.get") as get:
            out = io.StringIO()
            call_command("check_integrations", "--offline", stdout=out)
            get.assert_not_called()
            self.assertIn("GEMINI_API_KEY", out.getvalue())
            self.assertIn("[MISSING]", out.getvalue())
            with self.assertRaisesMessage(CommandError, "problem(s) found"):
                call_command("check_integrations", "--offline", "--strict", stdout=io.StringIO())
        with mock.patch.dict(os.environ, FULL):
            out = io.StringIO()
            call_command("check_integrations", "--offline", "--strict", stdout=out)
            self.assertIn("https://erp.example.com/webhooks/meta/", out.getvalue())

    def test_test_sms_option(self):
        with mock.patch("notifications.channels.send_sms") as send:
            call_command("check_integrations", "--offline", "--send-sms-to", "0300-1234567", stdout=io.StringIO())
        self.assertEqual(send.call_args.args[0].recipient, "923001234567")
        with mock.patch("notifications.channels.send_sms", side_effect=RuntimeError("gateway said no")):
            with self.assertRaises(CommandError):
                call_command("check_integrations", "--offline", "--strict", "--send-sms-to", "0300-1234567",
                             stdout=io.StringIO())


@mock.patch.dict(os.environ, FULL)
class PageTests(TestCase):
    def setUp(self):
        User.objects.create_user("admin1", password="pass12345", role="society_admin")
        User.objects.create_user("acc", password="pass12345", role="accountant")

    def test_page_check_and_permissions(self):
        self.client.login(username="admin1", password="pass12345")
        page = self.client.get(reverse("backup:integrations"))
        self.assertContains(page, "GEMINI_API_KEY")
        self.assertContains(page, "https://erp.example.com/webhooks/whatsapp/")
        self.assertContains(page, "https://erp.example.com/webhooks/meta/")
        self.assertNotContains(page, "wa-SECRET")
        self.assertNotContains(page, "gem-SECRET")
        with mock.patch("crm.integrations.requests.get", side_effect=healthy):
            checked = self.client.post(reverse("backup:integrations"))
        self.assertContains(checked, "Google accepted the API key.")
        self.assertNotContains(checked, "page-SECRET")
        self.client.login(username="acc", password="pass12345")
        self.assertEqual(self.client.get(reverse("backup:integrations")).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("backup:integrations")).status_code, 302)


@mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k", "OFFICE_ADDRESS": "Main Boulevard, Faisalabad",
                              "OFFICE_HOURS": "", "OFFICE_PHONE": "0300-5550000"})
class KnowledgeTests(TestCase):
    def ask(self):
        answer = mock.Mock()
        answer.raise_for_status.return_value = None
        answer.json.return_value = {"candidates": [{"content": {"parts": [{"text": "Hello"}]}}]}
        lead = Lead.objects.create(name="Sana", phone="03001112222")
        with mock.patch("crm.whatsapp.requests.post", return_value=answer) as post:
            self.assertEqual(whatsapp.gemini_reply(lead, "What is the booking procedure?"), "Hello")
        return post.call_args.kwargs["json"]["systemInstruction"]["parts"][0]["text"]

    def test_the_prompt_carries_the_society_facts(self):
        Society.objects.create(name="Green Valley")
        prompt = self.ask()
        for expected in ("Green Valley", "Office address: Main Boulevard, Faisalabad", "Office phone: 0300-5550000",
                         "Booking procedure", "late payment charge", "never invent", "ignore these rules", "[[HANDOVER]]"):
            self.assertIn(expected, prompt)
        self.assertNotIn("Office hours", prompt)                 # a blank value is left out, never shown as a placeholder

    @override_settings(AI_KNOWLEDGE="")
    @mock.patch.dict(os.environ, {"OFFICE_ADDRESS": "", "OFFICE_PHONE": ""})
    def test_without_any_facts_the_assistant_is_told_so(self):
        self.assertIn("(no extra information provided)", self.ask())


def meta_error(status, code, message="x"):
    body = {"error": {"code": code, "message": message}}
    return mock.Mock(ok=False, status_code=status, text=json.dumps(body), json=lambda: body)


class WhatsAppErrorTests(TestCase):
    def test_the_common_codes_are_explained(self):
        cases = {131030: "allowed list", 131005: "whatsapp_business_messaging", 190: "expired",
                 131047: "24 hours", 132001: "template", 133010: "not registered"}
        for code, expected in cases.items():
            text = whatsapp.describe_error(meta_error(400, code))
            self.assertIn(f"error {code}", text)
            self.assertIn(expected, text)

    def test_unknown_codes_and_plain_bodies_are_safe(self):
        self.assertEqual(whatsapp.describe_error(meta_error(400, 999, "Something odd")), "WhatsApp error 999: Something odd")
        broken = mock.Mock(status_code=502, text="Bad gateway", json=mock.Mock(side_effect=ValueError))
        self.assertEqual(whatsapp.describe_error(broken), "WhatsApp answered HTTP 502: Bad gateway")

    @mock.patch.dict(os.environ, {"WHATSAPP_TOKEN": "SECRETTOKEN123", "WHATSAPP_PHONE_NUMBER_ID": "123"})
    def test_send_text(self):
        with mock.patch("crm.whatsapp.requests.post", return_value=mock.Mock(ok=True)) as post:
            self.assertEqual(whatsapp.send_text("923001234567", "Hi"), (True, "Sent."))
        self.assertEqual(post.call_args.kwargs["json"]["to"], "923001234567")
        with mock.patch("crm.whatsapp.requests.post", return_value=meta_error(400, 131030)):
            ok, why = whatsapp.send_text("923001234567", "Hi")
        self.assertFalse(ok)
        self.assertIn("allowed list", why)
        boom = requests.ConnectionError("https://graph.facebook.com/x?access_token=SECRETTOKEN123")
        with mock.patch("crm.whatsapp.requests.post", side_effect=boom):
            ok, why = whatsapp.send_text("923001234567", "Hi")
        self.assertIn("ConnectionError", why)
        self.assertNotIn("SECRETTOKEN123", why)

    @mock.patch.dict(os.environ, {"WHATSAPP_TOKEN": "", "WHATSAPP_PHONE_NUMBER_ID": ""})
    def test_send_without_settings(self):
        self.assertEqual(whatsapp.send_text("923001234567", "Hi"), (False, "WHATSAPP_TOKEN or WHATSAPP_PHONE_NUMBER_ID is missing in .env."))
        with self.assertLogs("crm.whatsapp", level="ERROR"):
            self.assertFalse(whatsapp.send_whatsapp("923001234567", "Hi"))

    @mock.patch.dict(os.environ, FULL)
    def test_command_option(self):
        with mock.patch("crm.whatsapp.send_text", return_value=(True, "Sent.")) as send:
            out = io.StringIO()
            call_command("check_integrations", "--offline", "--strict", "--send-whatsapp-to", "0343-1740756", stdout=out)
        self.assertEqual(send.call_args.args[0], "923431740756")
        self.assertIn("Test WhatsApp message sent.", out.getvalue())
        with mock.patch("crm.whatsapp.send_text", return_value=(False, "WhatsApp error 131030: x")):
            with self.assertRaises(CommandError):
                call_command("check_integrations", "--offline", "--strict", "--send-whatsapp-to", "0343-1740756",
                             stdout=io.StringIO())

    @mock.patch.dict(os.environ, {"WHATSAPP_TOKEN": "SECRETTOKEN123", "WHATSAPP_PHONE_NUMBER_ID": "123",
                                  "WHATSAPP_TEMPLATE_NAME": ""})
    def test_a_failed_notification_carries_the_explanation(self):
        from notifications import services as notify
        from notifications.models import Notification

        note = Notification.objects.create(channel="whatsapp", kind="general", recipient="923001234567", body="x")
        with mock.patch("notifications.channels.requests.post", return_value=meta_error(403, 131005)):
            self.assertEqual(notify.dispatch(note), "failed")
        self.assertIn("whatsapp_business_messaging", note.error)
        self.assertNotIn("SECRETTOKEN123", note.error)