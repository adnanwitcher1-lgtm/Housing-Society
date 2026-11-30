from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from operations.models import Complaint, GatePass
from portal.models import Announcement
from sales.models import Booking, Customer, Installment, Payment
from society.models import Society


class Command(BaseCommand):
    help = "Day 3 demo data: receipts for paid installments, announcements, complaints, a gate pass, a cheque to verify."

    def handle(self, *args, **options):
        User = get_user_model()
        now = timezone.now()

        # 1) Receipts for installments that were marked paid by seed_sales (no Payment record yet).
        backfilled = 0
        for item in Installment.objects.filter(status=Installment.Status.PAID).select_related("booking"):
            if item.payments.filter(status=Payment.Status.VERIFIED).exists():
                continue
            Payment.objects.create(
                booking=item.booking,
                installment=item,
                amount=item.amount + item.late_fee_charged,
                late_fee=item.late_fee_charged,
                method=Payment.Method.CASH if item.pk % 2 else Payment.Method.BANK,
                status=Payment.Status.VERIFIED,
                paid_on=item.paid_on or item.due_date,
                verified_at=now,
            )
            backfilled += 1

        # 2) Spread the demo bookings over a few sales executives for the leaderboard.
        sellers = [User.objects.filter(username=name).first() for name in ("sara", "ali", "salesmanager")]
        sellers = [u for u in sellers if u]
        sara = sellers[0] if sellers else None
        if sara and len(sellers) > 1:
            for booking in Booking.objects.filter(booked_by=sara):
                booking.booked_by = sellers[booking.pk % len(sellers)]
                booking.save(update_fields=["booked_by"])

        # 3) Make sure the demo resident is linked to Ayesha Siddiqui.
        resident = User.objects.filter(username="resident").first()
        ayesha = Customer.objects.filter(full_name="Ayesha Siddiqui").first()
        if resident and ayesha and ayesha.user_id is None:
            ayesha.user = resident
            ayesha.save(update_fields=["user"])

        # 4) Announcements.
        society = Society.objects.first()
        if society:
            Announcement.objects.get_or_create(
                society=society, title="Possession Handover Drive - Block A",
                defaults={"body": "Allottees with 50%+ paid balance can apply for physical possession from the office.", "highlight": True},
            )
            Announcement.objects.get_or_create(
                society=society, title="Central Park Inauguration",
                defaults={"body": "Join us this Sunday at 4:30 PM at Phase 1 Central Park."},
            )

        # 5) A couple of tickets and a gate pass for the resident.
        if ayesha:
            plot = ayesha.bookings.filter(status=Booking.Status.CONFIRMED).first()
            plot = plot.plot if plot else None
            maintenance = User.objects.filter(username="maintenance").first()
            if not ayesha.complaints.exists():
                Complaint.objects.create(customer=ayesha, plot=plot, category="water", status="in_progress",
                                         assigned_to=maintenance, description="Low water pressure in morning hours on Street 4.")
                Complaint.objects.create(customer=ayesha, plot=plot, category="street_lights", status="pending",
                                         description="LED pole outside the plot flickers at night.")
            if not ayesha.gate_passes.exists():
                GatePass.objects.create(customer=ayesha, guest_name="Engr. Salman Ashraf", vehicle_no="FDN-4412")

        # 6) One cheque waiting for the accountant to verify (the earliest overdue installment of a customer).
        if not Payment.objects.filter(status=Payment.Status.PENDING).exists():
            today = timezone.localdate()
            item = (
                Installment.objects.filter(status=Installment.Status.PENDING, due_date__lt=today,
                                           booking__status=Booking.Status.CONFIRMED)
                .exclude(booking__customer=ayesha)
                .order_by("due_date").first()
            )
            if item:
                Payment.objects.create(booking=item.booking, installment=item, amount=item.amount_due,
                                       late_fee=item.late_fee, method=Payment.Method.CHEQUE, reference="CHQ-004411",
                                       status=Payment.Status.PENDING, paid_on=today)

        self.stdout.write(self.style.SUCCESS(
            f"Day 3 demo data ready ({backfilled} receipts created, {Payment.objects.count()} payments in total)."
        ))
