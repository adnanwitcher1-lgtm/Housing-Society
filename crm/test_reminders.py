import io
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from backup import jobs
from crm import reminders, services
from crm.models import FollowUp, Lead, LeadActivity, SiteVisit
from notifications.models import Notification
from society.models import Society

User = get_user_model()


class Base(TestCase):
    def setUp(self):
        self.now = timezone.now()
        Society.objects.create(name="Green Valley")
        self.mgr = User.objects.create_user("mgr", password="pass12345", role="sales_manager", email="mgr@example.com")
        self.ali = User.objects.create_user("ali", password="pass12345", role="sales_executive", email="ali@example.com")
        self.lead = Lead.objects.create(name="Sana Malik", phone="03001112222", email="sana@example.com",
                                        assigned_to=self.ali)

    def followup(self, delta, **kw):
        data = {"lead": self.lead, "due_at": self.now + delta, "assigned_to": self.ali, "note": "Discuss price"}
        data.update(kw)
        return FollowUp.objects.create(**data)


class FollowUpReminderTests(Base):
    def test_due_soon_reminds_the_owner_once(self):
        soon = self.followup(timedelta(minutes=30))
        self.followup(timedelta(hours=3))                              # too far away
        self.followup(timedelta(minutes=20), done=True)
        self.followup(timedelta(minutes=20), assigned_to=None)
        self.assertEqual(reminders.followup_reminders(self.now), 1)
        note = Notification.objects.get()
        self.assertEqual((note.kind, note.recipient, note.channel, note.dedupe_key),
                         ("followup", "ali@example.com", "email", f"fu-soon:{soon.pk}"))
        self.assertIn("Sana Malik", note.body)
        self.assertIn("Discuss price", note.body)
        self.assertEqual(reminders.followup_reminders(self.now), 0)
        self.assertEqual(Notification.objects.count(), 1)

    def test_closed_leads_are_ignored(self):
        self.lead.status = "lost"
        self.lead.save()
        self.followup(timedelta(minutes=30))
        self.assertEqual(reminders.followup_reminders(self.now), 0)


class EscalationTests(Base):
    def test_overdue_follow_ups_go_to_the_managers_once(self):
        late = self.followup(-timedelta(hours=30))
        self.followup(-timedelta(hours=5))                             # not late enough yet
        self.followup(-timedelta(hours=40), done=True)
        self.assertEqual(reminders.escalate_overdue_followups(self.now), 1)
        note = Notification.objects.get()
        self.assertEqual((note.recipient, note.kind), ("mgr@example.com", "followup"))
        for expected in ("OVERDUE", "30 hours", "Assigned to ali"):
            self.assertIn(expected, note.body)
        late.refresh_from_db()
        self.assertIsNotNone(late.escalated_at)
        self.assertTrue(LeadActivity.objects.filter(lead=self.lead, text__startswith="Follow-up is overdue").exists())
        self.assertEqual(reminders.escalate_overdue_followups(self.now), 0)
        self.assertEqual(Notification.objects.count(), 1)

    def test_escalation_is_recorded_even_when_no_manager_has_an_email(self):
        User.objects.filter(pk=self.mgr.pk).update(email="")
        late = self.followup(-timedelta(hours=30))
        self.assertEqual(reminders.escalate_overdue_followups(self.now), 1)
        late.refresh_from_db()
        self.assertIsNotNone(late.escalated_at)
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(reminders.escalate_overdue_followups(self.now), 0)


class VisitTests(Base):
    def test_scheduling_a_visit_confirms_it_to_the_lead(self):
        visit = services.schedule_visit(self.lead, self.ali, self.now + timedelta(days=2))
        notes = list(Notification.objects.filter(kind="visit"))
        self.assertEqual(sorted(n.channel for n in notes), ["email", "whatsapp"])
        self.assertTrue(all(n.lead == self.lead and n.customer is None for n in notes))
        body = notes[0].body
        for expected in ("Sana Malik", "Green Valley", "confirmed", "ali will meet you"):
            self.assertIn(expected, body)
        self.assertEqual({n.dedupe_key for n in notes}, {f"visit-confirm:{visit.pk}"})
        reminders.visit_confirmation(visit)
        self.assertEqual(Notification.objects.filter(kind="visit").count(), 2)       # no duplicates

    def test_a_confirmation_problem_never_blocks_scheduling(self):
        with mock.patch("crm.reminders.visit_confirmation", side_effect=RuntimeError("boom")), \
                self.assertLogs("crm.services", level="ERROR"):
            visit = services.schedule_visit(self.lead, self.ali, self.now + timedelta(days=1))
        self.assertTrue(SiteVisit.objects.filter(pk=visit.pk).exists())

    def test_reminder_shortly_before_the_visit(self):
        SiteVisit.objects.create(lead=self.lead, scheduled_at=self.now + timedelta(minutes=90))
        SiteVisit.objects.create(lead=self.lead, scheduled_at=self.now + timedelta(hours=5))
        SiteVisit.objects.create(lead=self.lead, scheduled_at=self.now + timedelta(minutes=30), status="done")
        self.assertEqual(reminders.visit_reminders(self.now), 3)       # whatsapp + email to the lead, email to the executive
        got = sorted((n.recipient, n.channel) for n in Notification.objects.filter(kind="visit"))
        self.assertEqual(got, [("923001112222", "whatsapp"), ("ali@example.com", "email"), ("sana@example.com", "email")])
        self.assertEqual(reminders.visit_reminders(self.now), 0)


class CommandAndJobTests(Base):
    def test_command_reports_counts(self):
        self.followup(timedelta(minutes=30))
        self.followup(-timedelta(hours=30))
        out = io.StringIO()
        call_command("crm_reminders", stdout=out)
        self.assertIn("Follow-up reminders queued: 1", out.getvalue())
        self.assertIn("Overdue follow-ups escalated: 1", out.getvalue())

    def test_the_frequent_group_queues_before_it_sends(self):
        self.assertEqual(jobs.GROUPS["frequent"], ["crm_reminders", "notifications"])
        with mock.patch("backup.jobs.call_command") as command:
            call_command("run_scheduled", "frequent", stdout=io.StringIO())
        self.assertEqual([c.args[0] for c in command.call_args_list], ["crm_reminders", "send_notifications"])