import io
import os
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from crm import ai, scoring, services
from crm.models import Lead, LeadActivity
from notifications.models import Notification
from society.models import Block, Phase, Plot, Society

User = get_user_model()
_phone = iter(range(3001000000, 3009999999))


def make_lead(**kw):
    data = {"name": "Test Lead", "phone": f"0{next(_phone)}"}
    data.update(kw)
    return Lead.objects.create(**data)


def gemini(answer):
    resp = mock.Mock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": answer}]}}]}
    return resp


class ScoringTests(TestCase):
    def setUp(self):
        self.mgr = User.objects.create_user("mgr", password="pass12345", role="sales_manager")

    def test_fresh_lead_is_warm(self):
        score, _ = scoring.calculate(make_lead())
        self.assertEqual(score, 35)
        self.assertEqual(scoring.temperature_for(score), "warm")

    def test_negotiation_with_budget_is_hot(self):
        lead = make_lead(status="negotiation", budget=5000000)
        scoring.rescore(lead)
        lead.refresh_from_db()
        self.assertEqual(lead.score, 78)
        self.assertEqual(lead.temperature, "hot")
        self.assertTrue(LeadActivity.objects.filter(lead=lead, text__startswith="Auto-scored Hot").exists())

    def test_stale_lead_is_cold(self):
        lead = make_lead()
        Lead.objects.filter(pk=lead.pk).update(created_at=timezone.now() - timedelta(days=40))
        lead.refresh_from_db()
        scoring.rescore(lead)
        lead.refresh_from_db()
        self.assertEqual(lead.score, 5)
        self.assertEqual(lead.temperature, "cold")

    def test_budget_covering_plot_price(self):
        society = Society.objects.create(name="S")
        block = Block.objects.create(phase=Phase.objects.create(society=society, name="P1"), name="A")
        plot = Plot.objects.create(block=block, plot_number="A-1", size_marla=5, price=1000000)
        score, reasons = scoring.calculate(make_lead(budget=900000, interested_plot=plot))
        self.assertEqual(score, 57)
        self.assertTrue(any("covers the plot price" in r for r in reasons))

    def test_ai_intent_points(self):
        lead = make_lead()
        base, _ = scoring.calculate(lead)
        lead.ai_intent = "high"
        self.assertEqual(scoring.calculate(lead)[0] - base, 20)
        lead.ai_intent = "low"
        self.assertEqual(scoring.calculate(lead)[0] - base, -12)

    def test_closed_lead_is_not_scored(self):
        lead = make_lead(status="won")
        scoring.rescore(lead)
        lead.refresh_from_db()
        self.assertEqual(lead.score, 0)
        self.assertIsNone(lead.scored_at)

    def test_manual_temperature_locks_and_auto_unlocks(self):
        lead = make_lead()
        services.set_temperature(lead, self.mgr, "hot")
        lead.refresh_from_db()
        self.assertTrue(lead.temperature_locked)
        self.assertEqual(lead.temperature, "hot")
        services.add_note(lead, self.mgr, "just a note")
        lead.refresh_from_db()
        self.assertEqual(lead.temperature, "hot")          # locked: scoring does not override
        services.set_temperature(lead, self.mgr, "auto")
        lead.refresh_from_db()
        self.assertFalse(lead.temperature_locked)
        self.assertEqual(lead.temperature, "warm")         # score 35

    def test_activity_hook_rescores(self):
        lead = make_lead()
        services.add_note(lead, self.mgr, "Spoke to him", call=True, outcome="connected")
        lead.refresh_from_db()
        self.assertEqual(lead.status, "contacted")
        self.assertEqual(lead.score, 43)                   # 30 + 5 contacted + 3 call + 5 recent
        self.assertIsNotNone(lead.scored_at)

    def test_create_lead_is_scored(self):
        lead = services.create_lead(self.mgr, name="New Buyer", phone="03005550000")
        self.assertIsNotNone(lead.scored_at)
        self.assertEqual(lead.score, 35)

    def test_hot_alert_emails_assigned_executive(self):
        ali = User.objects.create_user("ali", password="pass12345", role="sales_executive", email="ali@example.com")
        lead = make_lead(status="negotiation", budget=5000000, assigned_to=ali)
        scoring.rescore(lead)
        scoring.rescore(lead)
        note = Notification.objects.get(kind="hot_lead")
        self.assertEqual(note.recipient, "ali@example.com")
        self.assertEqual(note.channel, "email")
        self.assertIn(lead.reference, note.body)

    def test_hot_alert_skipped_without_email(self):
        bilal = User.objects.create_user("bilal", password="pass12345", role="sales_executive")
        scoring.rescore(make_lead(status="negotiation", budget=5000000, assigned_to=bilal))
        self.assertEqual(Notification.objects.count(), 0)


class IntentTests(TestCase):
    def lead_with_message(self):
        lead = make_lead()
        LeadActivity.objects.create(lead=lead, kind="note", text="WhatsApp in: I want to visit and book a plot")
        return lead

    @mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"})
    def test_high_intent(self):
        with mock.patch("crm.ai.requests.post", return_value=gemini("High.")):
            self.assertEqual(ai.classify_intent(self.lead_with_message()), "high")

    @mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"})
    def test_unexpected_answer_is_ignored(self):
        with mock.patch("crm.ai.requests.post", return_value=gemini("I think maybe")):
            self.assertEqual(ai.classify_intent(self.lead_with_message()), "")

    @mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""})
    def test_no_key_returns_empty(self):
        with mock.patch("crm.ai.requests.post") as post:
            self.assertEqual(ai.classify_intent(self.lead_with_message()), "")
        post.assert_not_called()

    @mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"})
    def test_no_whatsapp_messages_returns_empty(self):
        with mock.patch("crm.ai.requests.post") as post:
            self.assertEqual(ai.classify_intent(make_lead()), "")
        post.assert_not_called()


class CommandTests(TestCase):
    @mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"})
    def test_score_leads_with_ai(self):
        lead = make_lead()
        LeadActivity.objects.create(lead=lead, kind="note", text="WhatsApp in: I want to book")
        out = io.StringIO()
        with mock.patch("crm.ai.requests.post", return_value=gemini("high")):
            call_command("score_leads", "--ai", stdout=out)
        lead.refresh_from_db()
        self.assertEqual(lead.ai_intent, "high")
        self.assertEqual(lead.score, 55)                   # 30 + 5 recent + 20 AI
        self.assertIn("Scored 1", out.getvalue())

    @mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"})
    def test_score_leads_without_ai_does_not_call_gemini(self):
        lead = make_lead(budget=4000000)
        with mock.patch("crm.ai.requests.post") as post:
            call_command("score_leads", stdout=io.StringIO())
        post.assert_not_called()
        lead.refresh_from_db()
        self.assertEqual(lead.score, 43)                   # 30 + 8 budget + 5 recent
        self.assertEqual(lead.ai_intent, "")


class ViewTests(TestCase):
    def setUp(self):
        self.mgr = User.objects.create_user("mgr", password="pass12345", role="sales_manager")
        self.client.login(username="mgr", password="pass12345")
        self.low = make_lead(name="Low One")
        self.high = make_lead(name="High One", status="negotiation", budget=5000000)
        scoring.rescore(self.high)

    def test_list_sorts_by_score(self):
        html = self.client.get(reverse("crm:lead_list"), {"sort": "score"}).content.decode()
        self.assertLess(html.index("High One"), html.index("Low One"))

    def test_detail_shows_reasons(self):
        r = self.client.get(reverse("crm:lead_detail", args=[self.high.pk]))
        self.assertContains(r, "Why Hot?")
        self.assertContains(r, "Stage: Negotiation")

    def test_auto_option_unlocks_temperature(self):
        services.set_temperature(self.high, self.mgr, "cold")
        r = self.client.post(reverse("crm:lead_temperature", args=[self.high.pk]), {"temperature": "auto"})
        self.assertEqual(r.status_code, 302)
        self.high.refresh_from_db()
        self.assertFalse(self.high.temperature_locked)
        self.assertEqual(self.high.temperature, "hot")