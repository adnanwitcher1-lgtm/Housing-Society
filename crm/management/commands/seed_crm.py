from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from crm import services
from crm.models import FollowUp, Lead, SiteVisit
from society.models import Plot

# name, phone, source, status, temperature, size, budget (lac), note
LEADS = [
    ("Bilal Ahmed", "0300-1112233", "facebook", "new", "warm", "5 Marla", 45, "Saw the Facebook ad for Block A."),
    ("Hina Tariq", "0301-2223344", "instagram", "new", "cold", "10 Marla", 90, "Asked for the price list."),
    ("Usman Ghani", "0302-3334455", "whatsapp", "contacted", "warm", "1 Kanal", 150, "Wants a corner plot."),
    ("Farah Naz", "0303-4445566", "walk_in", "contacted", "hot", "5 Marla", 50, "Visited the sales office."),
    ("Kamran Shah", "0304-5556677", "facebook", "site_visit", "hot", "10 Marla", 95, "Site visit booked for the weekend."),
    ("Sadia Iqbal", "0305-6667788", "referral", "site_visit", "warm", "5 Marla", 48, "Referred by an existing resident."),
    ("Zeeshan Malik", "0306-7778899", "whatsapp", "negotiation", "hot", "1 Kanal", 160, "Asking for a discount on 12 monthly installments."),
    ("Rabia Anwar", "0307-8889900", "website", "negotiation", "warm", "10 Marla", 85, "Comparing with another society."),
    ("Tahir Mehmood", "0308-9990011", "instagram", "won", "hot", "5 Marla", 46, "Booked after the second visit."),
    ("Nida Hassan", "0309-0001122", "facebook", "lost", "cold", "5 Marla", 30, "Budget too low."),
    ("Imran Butt", "0310-1239876", "walk_in", "new", "warm", "10 Marla", 100, ""),
    ("Amna Siddiq", "0311-2348765", "manual", "contacted", "warm", "5 Marla", 44, "Called from the old customer list."),
]


class Command(BaseCommand):
    help = "Demo leads, follow-ups and site visits for the CRM. Safe to run more than once."

    def handle(self, *args, **options):
        User = get_user_model()
        team = list(User.objects.filter(role="sales_executive", is_active=True).order_by("username"))
        manager = User.objects.filter(role="sales_manager").first()
        if not team:
            self.stdout.write(self.style.ERROR("No sales executives found. Run seed_demo first."))
            return
        plots = list(Plot.objects.filter(status="available").order_by("plot_number")[:6])
        now = timezone.now()
        created = 0
        for i, (name, phone, source, status, temp, size, budget, note) in enumerate(LEADS):
            if Lead.objects.filter(name=name, phone=phone).exists():
                continue
            owner = team[i % len(team)]
            lead = services.create_lead(manager, assign_to=owner, name=name, phone=phone, source=source,
                                        interested_size=size, budget=budget * 100000, notes=note,
                                        interested_plot=plots[i % len(plots)] if plots and i % 3 == 0 else None)
            if status != "new":
                lead.status = status
                lead.lost_reason = note if status == "lost" else ""
            lead.temperature = temp
            lead.save()
            services.log(lead, owner, "status", f"Status moved to {lead.get_status_display()}.") if status != "new" else None
            if status in ("contacted", "site_visit", "negotiation"):
                services.log(lead, owner, "call", "Spoke on the phone and shared the price list.")
                FollowUp.objects.create(lead=lead, due_at=now + timedelta(days=(i % 4) - 1, hours=2), note="Call back about the offer",
                                        assigned_to=owner, created_by=owner)
            if status == "site_visit":
                SiteVisit.objects.create(lead=lead, plot=plots[0] if plots else None, scheduled_at=now + timedelta(days=2, hours=3), created_by=owner)
            created += 1
        self.stdout.write(self.style.SUCCESS(f"CRM demo ready: {created} new leads ({Lead.objects.count()} in total)."))
