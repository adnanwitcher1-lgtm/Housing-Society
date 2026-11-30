from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from operations.models import Complaint, GatePass, PropertyTransfer, Visitor
from operations import services
from sales.models import Booking, Customer


class Command(BaseCommand):
    help = "Day 4 demo data: ticket priorities and history, gate log entries, one transfer in progress."

    def handle(self, *args, **options):
        User = get_user_model()
        now = timezone.now()
        admin = User.objects.filter(username="societyadmin").first()
        guard = User.objects.filter(username="guard").first()
        maintenance = User.objects.filter(username="maintenance").first()
        customers = list(Customer.objects.filter(bookings__status=Booking.Status.CONFIRMED).distinct().order_by("pk"))

        # 1) Complaints: priorities, a few more tickets from other residents, history lines.
        priorities = {"water": "high", "electricity": "high", "street_lights": "medium", "security": "high"}
        for complaint in Complaint.objects.all():
            complaint.priority = priorities.get(complaint.category, complaint.priority)
            complaint.save(update_fields=["priority"])
        extra = [
            ("electricity", "Power fluctuation in the evening near Block B park.", "pending"),
            ("cleaning", "Garbage not collected for three days on Street 7.", "in_progress"),
            ("roads", "Water standing on the road after rain near the main gate.", "resolved"),
        ]
        for i, (category, text, status) in enumerate(extra):
            if not customers or Complaint.objects.filter(description=text).exists():
                continue
            owner = customers[i % len(customers)]
            booking = owner.bookings.filter(status=Booking.Status.CONFIRMED).first()
            complaint = Complaint.objects.create(
                customer=owner, plot=booking.plot if booking else None, category=category,
                description=text, priority="medium")
            if status != "pending" and maintenance:
                services.update_complaint(complaint, admin, assigned_to=maintenance, set_assignee=True, status=status,
                                          remarks="Team visited the site and fixed it." if status == "resolved" else None)

        # 2) Gate log: a few finished visits, one visitor waiting, one inside.
        if not Visitor.objects.exists():
            host = customers[0] if customers else None
            earlier = now - timedelta(hours=5)
            Visitor.objects.create(visitor_name="Kamran Electricians", cnic="33100-5551234-1", phone="0300-5551234",
                                   vehicle_no="LEA-2231", purpose="AC repair", host=host, status="exited",
                                   entered_at=earlier, exited_at=earlier + timedelta(hours=1), logged_by=guard)
            Visitor.objects.create(visitor_name="Daraz Delivery", phone="0301-1112233", vehicle_no="LHR-8890",
                                   purpose="Parcel delivery", host=host, status="denied", logged_by=guard)
            Visitor.objects.create(visitor_name="Bilal Ahmed", cnic="33100-7771234-5", phone="0321-7771234",
                                   purpose="Plot site visit", host=None, status="inside", entered_at=now - timedelta(minutes=40),
                                   logged_by=guard)
            Visitor.objects.create(visitor_name="Farhan Qureshi", phone="0345-1234567", vehicle_no="ISB-1180",
                                   purpose="Family visit", host=host, status="waiting", logged_by=guard)

        # 3) One pass already inside and one finished, next to the expected one from seed_day3.
        if customers and GatePass.objects.count() < 3:
            owner = customers[0]
            GatePass.objects.create(customer=owner, guest_name="Mr. Usman Tariq", vehicle_no="LEB-5521",
                                    status="inside", entered_at=now - timedelta(hours=1))
            GatePass.objects.create(customer=owner, guest_name="Ms. Hina Shah", status="exited",
                                    entered_at=now - timedelta(hours=6), exited_at=now - timedelta(hours=4))

        # 4) A transfer waiting for the fee: pick a booking with no overdue installments.
        if not PropertyTransfer.objects.exists():
            today = timezone.localdate()
            for booking in Booking.objects.filter(status=Booking.Status.CONFIRMED).select_related("customer", "plot"):
                if services.dues_problem(booking) == "":
                    transfer = services.create_transfer(
                        booking, new_owner_name="Imran Malik", new_owner_cnic="35202-9876543-1",
                        new_owner_phone="0333-9876543", new_owner_address="House 12, Johar Town, Lahore",
                        reason="Sold to a family member", user=admin)
                    services.clear_dues(transfer)
                    self.stdout.write(f"  transfer {transfer.reference} created for plot {booking.plot.plot_number}")
                    break

        self.stdout.write(self.style.SUCCESS(
            f"Day 4 demo data ready ({Complaint.objects.count()} tickets, {Visitor.objects.count()} visitors, "
            f"{GatePass.objects.count()} passes, {PropertyTransfer.objects.count()} transfers)."))
