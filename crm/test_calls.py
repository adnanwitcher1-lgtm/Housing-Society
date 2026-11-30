from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from crm import services
from crm.models import Lead, LeadActivity

User = get_user_model()
_phone = iter(range(3101000000, 3109999999))


def make_lead(**kw):
    data = {"name": "Call Lead", "phone": f"0{next(_phone)}"}
    data.update(kw)
    return Lead.objects.create(**data)


class CallOutcomeTests(TestCase):
    def setUp(self):
        self.mgr = User.objects.create_user("mgr", password="pass12345", role="sales_manager")

    def test_call_requires_outcome(self):
        with self.assertRaises(ValidationError):
            services.add_note(make_lead(), self.mgr, "hello", call=True)

    def test_connected_call_moves_new_to_contacted(self):
        lead = make_lead()
        services.add_note(lead, self.mgr, "Spoke", call=True, outcome="connected")
        lead.refresh_from_db()
        self.assertEqual(lead.status, "contacted")

    def test_unreached_call_keeps_status_and_gets_default_text(self):
        lead = make_lead()
        services.add_note(lead, self.mgr, "", call=True, outcome="no_answer")
        lead.refresh_from_db()
        self.assertEqual(lead.status, "new")
        call = LeadActivity.objects.get(lead=lead, kind="call")
        self.assertEqual(call.text, "Call: No answer")
        self.assertEqual(call.outcome, "no_answer")

    def test_response_is_dropped_unless_connected(self):
        lead = make_lead()
        services.add_note(lead, self.mgr, "", call=True, outcome="busy", response="interested")
        self.assertEqual(LeadActivity.objects.get(lead=lead, kind="call").response, "")

    def test_note_requires_text(self):
        with self.assertRaises(ValidationError):
            services.add_note(make_lead(), self.mgr, "   ")

    def test_interested_call_raises_score(self):
        lead = make_lead()
        services.add_note(lead, self.mgr, "Wants 5 marla", call=True, outcome="connected", response="interested")
        lead.refresh_from_db()
        self.assertEqual(lead.score, 51)       # 30 + 5 contacted + 3 call + 8 interested + 5 recent

    def test_unreached_call_adds_no_points(self):
        lead = make_lead()
        services.add_note(lead, self.mgr, "", call=True, outcome="no_answer")
        lead.refresh_from_db()
        self.assertEqual(lead.score, 35)       # 30 + 5 recent only

    def test_not_interested_lowers_score(self):
        lead = make_lead()
        services.add_note(lead, self.mgr, "No thanks", call=True, outcome="connected", response="not_interested")
        lead.refresh_from_db()
        self.assertEqual(lead.score, 28)       # 30 + 5 contacted + 3 call - 15 + 5 recent

    def test_note_view_saves_call_with_outcome(self):
        lead = make_lead()
        self.client.login(username="mgr", password="pass12345")
        r = self.client.post(reverse("crm:lead_note", args=[lead.pk]),
                             {"kind": "call", "outcome": "connected", "response": "interested", "text": ""})
        self.assertEqual(r.status_code, 302)
        call = LeadActivity.objects.get(lead=lead, kind="call")
        self.assertEqual((call.outcome, call.response, call.text), ("connected", "interested", "Call: Connected"))

    def test_note_view_rejects_call_without_outcome(self):
        lead = make_lead()
        self.client.login(username="mgr", password="pass12345")
        r = self.client.post(reverse("crm:lead_note", args=[lead.pk]), {"kind": "call", "text": "hello"})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(LeadActivity.objects.filter(lead=lead, kind="call").exists())