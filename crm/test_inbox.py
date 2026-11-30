from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from crm import inbox, whatsapp
from crm.models import Lead, LeadActivity
from notifications.models import Notification

User = get_user_model()
PHONE = "923001234567"


def payload(msg_id, phone, name, text):
    return {"entry": [{"changes": [{"value": {
        "contacts": [{"wa_id": phone, "profile": {"name": name}}],
        "messages": [{"id": msg_id, "from": phone, "type": "text", "text": {"body": text}}],
    }}]}]}


class IncomingTests(TestCase):
    def run_payload(self, msg_id, text, reply="ok", send_ok=True):
        with mock.patch("crm.whatsapp.gemini_reply", return_value=reply) as gemini, \
                mock.patch("crm.whatsapp.send_whatsapp", return_value=send_ok) as send:
            whatsapp.handle_payload(payload(msg_id, PHONE, "Ali", text))
        return gemini, send

    def test_incoming_message_gets_ai_reply(self):
        _, send = self.run_payload("t-ai-1", "price of 5 marla?", "Plot A-1 is 5 marla.")
        lead = Lead.objects.get()
        self.assertEqual(lead.phone, "+" + PHONE)
        send.assert_called_once_with(PHONE, "Plot A-1 is 5 marla.")
        self.assertEqual(lead.wa_unread, 1)
        self.assertFalse(lead.wa_handover)
        self.assertIsNotNone(lead.wa_last_message_at)
        thread = inbox.thread(lead)
        self.assertEqual([m["incoming"] for m in thread], [True, False])
        self.assertEqual(thread[1]["who"], "AI assistant")

    def test_handover_tag_pauses_ai_and_alerts_executive(self):
        User.objects.create_user("ali", password="pass12345", role="sales_executive", email="ali@example.com")
        _, send = self.run_payload("t-ho-1", "I want to book", "Our executive will call you. [[HANDOVER]]")
        send.assert_called_once_with(PHONE, "Our executive will call you.")
        lead = Lead.objects.get()
        self.assertTrue(lead.wa_handover)
        self.assertTrue(LeadActivity.objects.filter(lead=lead, text__startswith="AI handed").exists())
        note = Notification.objects.get(kind="general")
        self.assertEqual(note.recipient, "ali@example.com")
        self.assertIn("handed", note.body)

    def test_fallback_reply_hands_over(self):
        self.run_payload("t-fb-1", "hello", whatsapp.FALLBACK_REPLY)
        self.assertTrue(Lead.objects.get().wa_handover)

    def test_ai_stays_silent_when_a_person_has_taken_over(self):
        ali = User.objects.create_user("ali", password="pass12345", role="sales_executive", email="ali@example.com")
        lead = Lead.objects.create(name="Ali", phone="+" + PHONE, wa_handover=True, assigned_to=ali)
        gemini, send = self.run_payload("t-hu-1", "hello?")
        gemini.assert_not_called()
        send.assert_not_called()
        lead.refresh_from_db()
        self.assertEqual(lead.wa_unread, 1)
        self.assertIn("New WhatsApp message", Notification.objects.get(kind="general").body)

    def test_meta_retry_is_ignored(self):
        self.run_payload("t-dup-1", "hello")
        gemini, _ = self.run_payload("t-dup-1", "hello")
        gemini.assert_not_called()
        self.assertEqual(LeadActivity.objects.filter(text="WhatsApp in: hello").count(), 1)


class InboxServiceTests(TestCase):
    def setUp(self):
        self.mgr = User.objects.create_user("mgr", password="pass12345", role="sales_manager")
        self.lead = Lead.objects.create(name="Ali", phone="+" + PHONE, wa_last_message_at=timezone.now(), wa_unread=2)

    def test_reply_inside_window_sends_and_takes_over(self):
        with mock.patch("crm.whatsapp.send_whatsapp", return_value=True) as send:
            inbox.send_reply(self.lead, self.mgr, "  Hello there ")
        send.assert_called_once_with(PHONE, "Hello there")
        activity = LeadActivity.objects.get(lead=self.lead, text="WhatsApp out: Hello there")
        self.assertEqual(activity.user, self.mgr)
        self.lead.refresh_from_db()
        self.assertTrue(self.lead.wa_handover)
        self.assertEqual(self.lead.wa_unread, 0)
        self.assertTrue(LeadActivity.objects.filter(lead=self.lead, text="Chat taken over by mgr.").exists())

    def test_reply_after_24_hours_is_refused(self):
        self.lead.wa_last_message_at = timezone.now() - timedelta(hours=25)
        with mock.patch("crm.whatsapp.send_whatsapp", return_value=True) as send:
            with self.assertRaises(ValidationError):
                inbox.send_reply(self.lead, self.mgr, "Hello")
        send.assert_not_called()

    def test_reply_validation(self):
        with self.assertRaises(ValidationError):
            inbox.send_reply(self.lead, self.mgr, "   ")
        with self.assertRaises(ValidationError):
            inbox.send_reply(self.lead, self.mgr, "x" * 381)

    def test_failed_send_is_reported_and_not_logged(self):
        with mock.patch("crm.whatsapp.send_whatsapp", return_value=False):
            with self.assertRaises(ValidationError):
                inbox.send_reply(self.lead, self.mgr, "Hello")
        self.assertFalse(LeadActivity.objects.filter(lead=self.lead, text__startswith="WhatsApp out").exists())

    def test_give_back_to_ai(self):
        inbox.hand_over(self.lead, self.mgr, "taken")
        self.assertTrue(self.lead.wa_handover)
        self.assertTrue(inbox.give_back_to_ai(self.lead, self.mgr))
        self.lead.refresh_from_db()
        self.assertFalse(self.lead.wa_handover)
        self.assertTrue(LeadActivity.objects.filter(lead=self.lead, text__startswith="Chat given back").exists())

    def test_thread_labels_senders(self):
        LeadActivity.objects.create(lead=self.lead, kind="note", text="WhatsApp in: hi")
        LeadActivity.objects.create(lead=self.lead, kind="note", text="WhatsApp out: hello")
        LeadActivity.objects.create(lead=self.lead, kind="note", text="WhatsApp out: bye", user=self.mgr)
        LeadActivity.objects.create(lead=self.lead, kind="note", text="A normal note")
        thread = inbox.thread(self.lead)
        self.assertEqual([(m["incoming"], m["who"], m["body"]) for m in thread],
                         [(True, "Ali", "hi"), (False, "AI assistant", "hello"), (False, "mgr", "bye")])


class InboxViewTests(TestCase):
    def setUp(self):
        self.mgr = User.objects.create_user("mgr", password="pass12345", role="sales_manager")
        self.ali = User.objects.create_user("ali", password="pass12345", role="sales_executive")
        self.bilal = User.objects.create_user("bilal", password="pass12345", role="sales_executive")
        now = timezone.now()
        self.lead1 = Lead.objects.create(name="Sana Khan", phone="03001110001", assigned_to=self.ali,
                                         wa_last_message_at=now, wa_unread=2)
        self.lead2 = Lead.objects.create(name="Bilal Shah", phone="03001110002", assigned_to=self.bilal,
                                         wa_last_message_at=now)
        LeadActivity.objects.create(lead=self.lead1, kind="note", text="WhatsApp in: hi there")

    def test_inbox_and_chat_pages(self):
        self.client.login(username="mgr", password="pass12345")
        r = self.client.get(reverse("crm:inbox"))
        self.assertContains(r, "Sana Khan")
        self.assertContains(r, "2 new")
        r = self.client.get(reverse("crm:chat", args=[self.lead1.pk]))
        self.assertContains(r, "hi there")
        self.lead1.refresh_from_db()
        self.assertEqual(self.lead1.wa_unread, 0)

    def test_reply_and_mode_endpoints(self):
        self.client.login(username="mgr", password="pass12345")
        with mock.patch("crm.whatsapp.send_whatsapp", return_value=True):
            r = self.client.post(reverse("crm:chat_reply", args=[self.lead1.pk]), {"text": "Hello Sana"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(LeadActivity.objects.filter(lead=self.lead1, text="WhatsApp out: Hello Sana").exists())
        self.client.post(reverse("crm:chat_mode", args=[self.lead1.pk]), {"mode": "ai"})
        self.lead1.refresh_from_db()
        self.assertFalse(self.lead1.wa_handover)
        self.client.post(reverse("crm:chat_mode", args=[self.lead1.pk]), {"mode": "human"})
        self.lead1.refresh_from_db()
        self.assertTrue(self.lead1.wa_handover)

    def test_executive_sees_only_own_chats(self):
        self.client.login(username="ali", password="pass12345")
        self.assertEqual(self.client.get(reverse("crm:chat", args=[self.lead1.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("crm:chat", args=[self.lead2.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("crm:inbox")), "Bilal Shah")

    def test_guard_is_blocked(self):
        User.objects.create_user("guard1", password="pass12345", role="security_guard")
        self.client.login(username="guard1", password="pass12345")
        self.assertEqual(self.client.get(reverse("crm:inbox")).status_code, 403)