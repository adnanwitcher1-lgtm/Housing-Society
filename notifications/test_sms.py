import os
from unittest import mock

import requests
from django.test import TestCase, override_settings

from crm.models import Lead
from notifications import services
from notifications.models import Notification
from sales.models import Customer

SMS_ENV = {
    "SMS_GATEWAY_URL": "https://sms.example.com/send", "SMS_API_KEY": "KEY123", "SMS_SENDER_ID": "GVALLEY",
    "SMS_PARAMS": '{"apikey": "{api_key}", "to": "{to}", "text": "{message}", "from": "{sender}"}',
    "SMS_HEADERS": '{"Authorization": "Bearer {api_key}"}', "SMS_METHOD": "POST", "SMS_BODY_FORMAT": "json",
    "SMS_PHONE_FORMAT": "92", "SMS_SUCCESS_CONTAINS": "",
}


def reply(text="OK", status=200):
    return mock.Mock(ok=status < 400, status_code=status, text=text)


class ChannelSelectionTests(TestCase):
    def setUp(self):
        self.customer = Customer.objects.create(full_name="Ali Khan", phone="0300-1234567",
                                                email="ali@example.com", cnic="33100-1234567-1")

    def channels(self, **kw):
        notes = services.queue(self.customer, Notification.Kind.GENERAL, "Hi", "Hello", **kw)
        return sorted(n.channel for n in notes)

    def test_sms_is_off_by_default(self):
        self.assertEqual(self.channels(), ["email", "whatsapp"])

    @override_settings(NOTIFY_SMS=True)
    def test_all_three_channels(self):
        self.assertEqual(self.channels(), ["email", "sms", "whatsapp"])
        self.assertEqual(Notification.objects.get(channel="sms").recipient, "923001234567")

    @override_settings(NOTIFY_SMS=True, NOTIFY_WHATSAPP=False, NOTIFY_EMAIL=False)
    def test_channels_can_be_switched_off(self):
        self.assertEqual(self.channels(), ["sms"])

    def test_a_lead_can_be_messaged_too(self):
        lead = Lead.objects.create(name="Sana", phone="03001112222", email="sana@example.com")
        notes = services.queue_contact(lead=lead, phone=lead.phone, email=lead.email, kind="visit",
                                       subject="Hi", body="Hello")
        self.assertEqual(sorted(n.channel for n in notes), ["email", "whatsapp"])
        self.assertTrue(all(n.lead == lead and n.customer is None for n in notes))


@mock.patch.dict(os.environ, SMS_ENV)
@override_settings(NOTIFY_SMS=True, NOTIFY_WHATSAPP=False, NOTIFY_EMAIL=False)
class GatewayTests(TestCase):
    def setUp(self):
        customer = Customer.objects.create(full_name="Ali Khan", phone="0300-1234567", cnic="33100-1234567-1")
        self.customer = customer

    def note(self, body="Hello there"):
        return services.queue(self.customer, Notification.Kind.GENERAL, "Hi", body)[0]

    def test_not_configured_is_skipped(self):
        note = self.note()
        with mock.patch.dict(os.environ, {"SMS_GATEWAY_URL": ""}):
            self.assertEqual(services.dispatch(note), "skipped")
        self.assertIn("not configured", note.error)

    def test_json_request_is_built_from_the_template(self):
        note = self.note()
        with mock.patch("notifications.channels.requests.request", return_value=reply()) as request:
            self.assertEqual(services.dispatch(note), "sent")
        self.assertEqual(request.call_args.args, ("POST", "https://sms.example.com/send"))
        kwargs = request.call_args.kwargs
        self.assertEqual(kwargs["json"], {"apikey": "KEY123", "to": "923001234567", "text": "Hello there", "from": "GVALLEY"})
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer KEY123"})

    def test_get_and_form_styles(self):
        with mock.patch.dict(os.environ, {"SMS_METHOD": "GET"}), \
                mock.patch("notifications.channels.requests.request", return_value=reply()) as request:
            services.dispatch(self.note())
        self.assertEqual(request.call_args.args[0], "GET")
        self.assertEqual(request.call_args.kwargs["params"]["to"], "923001234567")
        self.assertNotIn("json", request.call_args.kwargs)
        with mock.patch.dict(os.environ, {"SMS_BODY_FORMAT": "form"}), \
                mock.patch("notifications.channels.requests.request", return_value=reply()) as request:
            services.dispatch(self.note("Second"))
        self.assertEqual(request.call_args.kwargs["data"]["text"], "Second")

    def test_phone_formats(self):
        for style, expected in (("92", "923001234567"), ("plus", "+923001234567"), ("local", "03001234567")):
            with mock.patch.dict(os.environ, {"SMS_PHONE_FORMAT": style}), \
                    mock.patch("notifications.channels.requests.request", return_value=reply()) as request:
                services.dispatch(self.note(f"Format {style}"))
            self.assertEqual(request.call_args.kwargs["json"]["to"], expected, style)

    def test_the_success_marker_is_checked(self):
        with mock.patch.dict(os.environ, {"SMS_SUCCESS_CONTAINS": "success"}):
            bad = self.note("One")
            with mock.patch("notifications.channels.requests.request", return_value=reply("error: bad number")):
                self.assertEqual(services.dispatch(bad), "failed")
            self.assertIn("answered 200", bad.error)
            good = self.note("Two")
            with mock.patch("notifications.channels.requests.request", return_value=reply("Success id=5")):
                self.assertEqual(services.dispatch(good), "sent")

    def test_a_gateway_outage_never_leaks_the_key(self):
        note = self.note()
        boom = requests.ConnectionError("HTTPSConnectionPool: /send?apikey=SECRETKEY")
        with mock.patch("notifications.channels.requests.request", side_effect=boom):
            self.assertEqual(services.dispatch(note), "failed")
        self.assertIn("unreachable", note.error)
        self.assertNotIn("SECRETKEY", note.error)

    def test_a_broken_template_is_reported_not_retried(self):
        note = self.note()
        with mock.patch.dict(os.environ, {"SMS_PARAMS": "not json"}):
            self.assertEqual(services.dispatch(note), "skipped")
        self.assertIn("not valid JSON", note.error)

    def test_long_messages_are_cut(self):
        with mock.patch("notifications.channels.requests.request", return_value=reply()) as request:
            services.dispatch(self.note("x" * 900))
        self.assertEqual(len(request.call_args.kwargs["json"]["text"]), 600)