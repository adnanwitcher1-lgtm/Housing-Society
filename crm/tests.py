import os
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from crm import services
from crm.models import Lead

User = get_user_model()


class LeadServiceTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user("mgr", password="pass12345", role="sales_manager")
        self.ali = User.objects.create_user("ali", password="pass12345", role="sales_executive")
        self.bilal = User.objects.create_user("bilal", password="pass12345", role="sales_executive")

    def test_duplicate_phone_is_refused(self):
        services.create_lead(self.manager, name="Ahmed", phone="0300-1234567")
        with self.assertRaises(services.DuplicateLead):
            services.create_lead(self.manager, name="Ahmed 2", phone="+92 300 1234567")
        self.assertEqual(Lead.objects.count(), 1)

    def test_round_robin_gives_different_executives(self):
        first = services.create_lead(self.manager, name="One", phone="03001111111")
        second = services.create_lead(self.manager, name="Two", phone="03002222222")
        self.assertIsNotNone(first.assigned_to)
        self.assertNotEqual(first.assigned_to, second.assigned_to)


class WhatsAppWebhookTests(TestCase):
    URL = "/webhooks/whatsapp/"

    @mock.patch.dict(os.environ, {"WHATSAPP_VERIFY_TOKEN": "tok123"})
    def test_verification_ok(self):
        r = self.client.get(self.URL, {"hub.mode": "subscribe", "hub.verify_token": "tok123", "hub.challenge": "777"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content.decode(), "777")

    @mock.patch.dict(os.environ, {"WHATSAPP_VERIFY_TOKEN": "tok123"})
    def test_verification_wrong_token(self):
        r = self.client.get(self.URL, {"hub.mode": "subscribe", "hub.verify_token": "bad", "hub.challenge": "777"})
        self.assertEqual(r.status_code, 403)