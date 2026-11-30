import hashlib
import hmac
import io
import json
import os
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from crm import leads_ads
from crm.models import Lead, LeadActivity
from notifications.models import Notification

User = get_user_model()
ENV = {"META_PAGE_TOKEN": "tok", "META_APP_SECRET": "", "WHATSAPP_APP_SECRET": ""}
LEADGEN = "111111111111111"


def graph_lead(name="Ayesha Khan", phone="+923001234567", extra=None, platform="fb"):
    fields = [{"name": "full_name", "values": [name]}, {"name": "phone_number", "values": [phone]},
              {"name": "email", "values": ["ayesha@example.com"]}] + (extra or [])
    return {"id": "1", "platform": platform, "campaign_name": "Eid Offer", "ad_name": "5 Marla Plots",
            "form_id": "99", "field_data": fields}


def response(data):
    r = mock.Mock()
    r.raise_for_status.return_value = None
    r.json.return_value = data
    return r


class ParseTests(TestCase):
    def test_maps_fields_and_notes(self):
        data = graph_lead(extra=[{"name": "plot_size", "values": ["5 Marla"]},
                                 {"name": "budget", "values": ["5,000,000"]},
                                 {"name": "when_do_you_plan_to_buy?", "values": ["This month"]}])
        f = leads_ads.parse(data)
        self.assertEqual((f["name"], f["phone"], f["email"]), ("Ayesha Khan", "+923001234567", "ayesha@example.com"))
        self.assertEqual((f["interested_size"], f["budget"], f["source"]), ("5 Marla", 5000000, "facebook"))
        self.assertIn("This month", f["notes"])
        self.assertIn("Campaign: Eid Offer", f["notes"])
        self.assertIn("Ad: 5 Marla Plots", f["notes"])

    def test_unparseable_budget_goes_to_notes(self):
        f = leads_ads.parse(graph_lead(extra=[{"name": "budget", "values": ["50 lakh"]}]))
        self.assertIsNone(f["budget"])
        self.assertIn("50 lakh", f["notes"])

    def test_instagram_source(self):
        self.assertEqual(leads_ads.parse(graph_lead(platform="ig"))["source"], "instagram")

    def test_first_and_last_name(self):
        data = {"field_data": [{"name": "first_name", "values": ["Sana"]}, {"name": "last_name", "values": ["Malik"]},
                               {"name": "phone_number", "values": ["03001112222"]}]}
        self.assertEqual(leads_ads.parse(data)["name"], "Sana Malik")


@mock.patch.dict(os.environ, ENV)
class ProcessTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_creates_lead_assigns_and_alerts(self):
        ali = User.objects.create_user("ali", password="pass12345", role="sales_executive", email="ali@example.com")
        with mock.patch("crm.leads_ads.requests.get", return_value=response(graph_lead())) as get:
            lead = leads_ads.process_leadgen(LEADGEN)
        self.assertEqual((lead.name, lead.phone, lead.source), ("Ayesha Khan", "+923001234567", "facebook"))
        self.assertEqual(lead.external_id, f"meta:{LEADGEN}")
        self.assertEqual(lead.assigned_to, ali)
        self.assertIn(LEADGEN, get.call_args.args[0])
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer tok")
        note = Notification.objects.get(kind="general")
        self.assertEqual(note.recipient, "ali@example.com")
        self.assertIn("New Facebook lead", note.body)

    def test_same_leadgen_is_imported_once(self):
        with mock.patch("crm.leads_ads.requests.get", return_value=response(graph_lead())) as get:
            self.assertIsNotNone(leads_ads.process_leadgen(LEADGEN))
            self.assertIsNone(leads_ads.process_leadgen(LEADGEN))
        self.assertEqual(Lead.objects.count(), 1)
        self.assertEqual(get.call_count, 1)

    def test_duplicate_phone_adds_note_not_lead(self):
        Lead.objects.create(name="Old Lead", phone="03001234567")
        with mock.patch("crm.leads_ads.requests.get", return_value=response(graph_lead())):
            self.assertIsNone(leads_ads.process_leadgen(LEADGEN))
        self.assertEqual(Lead.objects.count(), 1)
        self.assertTrue(LeadActivity.objects.filter(text="Repeat enquiry from Ayesha Khan via Facebook.").exists())

    def test_lead_without_phone_is_not_imported(self):
        data = {"field_data": [{"name": "full_name", "values": ["No Phone"]}]}
        with mock.patch("crm.leads_ads.requests.get", return_value=response(data)):
            self.assertIsNone(leads_ads.process_leadgen(LEADGEN))
        self.assertEqual(Lead.objects.count(), 0)

    def test_graph_failure_allows_a_retry(self):
        with mock.patch("crm.leads_ads.requests.get", side_effect=[RuntimeError("boom"), response(graph_lead())]):
            with self.assertLogs("crm.leads_ads", level="ERROR"):
                self.assertIsNone(leads_ads.process_leadgen(LEADGEN))
            self.assertEqual(Lead.objects.count(), 0)
            self.assertIsNotNone(leads_ads.process_leadgen(LEADGEN))
        self.assertEqual(Lead.objects.count(), 1)

    @mock.patch.dict(os.environ, {"META_PAGE_TOKEN": ""})
    def test_missing_token_fails_cleanly(self):
        with mock.patch("crm.leads_ads.requests.get") as get:
            with self.assertLogs("crm.leads_ads", level="ERROR"):
                self.assertIsNone(leads_ads.process_leadgen(LEADGEN))
        get.assert_not_called()

    def test_invalid_leadgen_id_is_ignored(self):
        with mock.patch("crm.leads_ads.requests.get") as get:
            self.assertIsNone(leads_ads.process_leadgen("../evil"))
        get.assert_not_called()


@mock.patch.dict(os.environ, ENV)
class PayloadTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_only_leadgen_changes_are_processed(self):
        payload = {"object": "page", "entry": [{"id": "1", "changes": [
            {"field": "feed", "value": {"leadgen_id": "999999999999999"}},
            {"field": "leadgen", "value": {"leadgen_id": LEADGEN}},
        ]}]}
        with mock.patch("crm.leads_ads.requests.get", return_value=response(graph_lead())) as get:
            leads_ads.handle_payload(payload)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(Lead.objects.get().external_id, f"meta:{LEADGEN}")


class WebhookTests(TestCase):
    def setUp(self):
        cache.clear()
        self.url = reverse("crm:meta_webhook")
        self.payload = {"object": "page", "entry": [{"id": "1", "changes": [
            {"field": "leadgen", "value": {"leadgen_id": LEADGEN}}]}]}

    @mock.patch.dict(os.environ, {"META_VERIFY_TOKEN": "vt"})
    def test_verification_ok(self):
        r = self.client.get(self.url, {"hub.mode": "subscribe", "hub.verify_token": "vt", "hub.challenge": "42"})
        self.assertEqual((r.status_code, r.content.decode()), (200, "42"))

    def test_verification_refused(self):
        with mock.patch.dict(os.environ, {"META_VERIFY_TOKEN": "vt"}):
            r = self.client.get(self.url, {"hub.mode": "subscribe", "hub.verify_token": "bad", "hub.challenge": "42"})
            self.assertEqual(r.status_code, 403)
        with mock.patch.dict(os.environ, {"META_VERIFY_TOKEN": ""}):
            r = self.client.get(self.url, {"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "42"})
            self.assertEqual(r.status_code, 403)

    @mock.patch.dict(os.environ, ENV)
    def test_post_creates_lead(self):
        with mock.patch("crm.meta_webhook._spawn", side_effect=lambda f, *a: f(*a)), \
                mock.patch("crm.leads_ads.requests.get", return_value=response(graph_lead())):
            r = self.client.post(self.url, data=json.dumps(self.payload), content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Lead.objects.count(), 1)

    @mock.patch.dict(os.environ, {**ENV, "META_APP_SECRET": "s3cret"})
    def test_signature_is_checked(self):
        body = json.dumps(self.payload).encode()
        with mock.patch("crm.meta_webhook._spawn", side_effect=lambda f, *a: f(*a)), \
                mock.patch("crm.leads_ads.requests.get", return_value=response(graph_lead())):
            bad = self.client.post(self.url, data=body, content_type="application/json",
                                   HTTP_X_HUB_SIGNATURE_256="sha256=bad")
            self.assertEqual(bad.status_code, 403)
            self.assertEqual(Lead.objects.count(), 0)
            sig = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
            good = self.client.post(self.url, data=body, content_type="application/json",
                                    HTTP_X_HUB_SIGNATURE_256=sig)
            self.assertEqual(good.status_code, 200)
        self.assertEqual(Lead.objects.count(), 1)


class CommandTests(TestCase):
    @mock.patch.dict(os.environ, ENV)
    def test_import_meta_lead_command(self):
        cache.clear()
        out = io.StringIO()
        with mock.patch("crm.leads_ads.requests.get", return_value=response(graph_lead())):
            call_command("import_meta_lead", LEADGEN, stdout=out)
        self.assertIn("Imported", out.getvalue())
        self.assertEqual(Lead.objects.get().name, "Ayesha Khan")