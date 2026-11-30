from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from sales.models import Booking, Customer, Installment
from sales.services import add_months, build_schedule
from society.models import Plot


class Command(BaseCommand):
    help = "Create demo customers, bookings and installments for plots that are booked/sold (run seed_demo first)."

    def handle(self, *args, **options):
        User = get_user_model()
        today = timezone.localdate()
        seller = User.objects.filter(username="sara").first()
        resident = User.objects.filter(username="resident").first()

        plots = Plot.objects.filter(status__in=[Plot.Status.BOOKED, Plot.Status.SOLD]).exclude(owner_name="").order_by("id")
        created = 0
        for index, plot in enumerate(plots):
            if plot.bookings.filter(status=Booking.Status.CONFIRMED).exists():
                continue

            cnic = f"33100-{1000000 + index * 7919:07d}-{index % 10}"
            customer, _ = Customer.objects.get_or_create(
                cnic=cnic,
                defaults={
                    "full_name": plot.owner_name,
                    "phone": f"+92 3{index % 5}5 {7000000 + index * 1311}",
                    "address": "Faisalabad",
                    "nominee_name": "Family member",
                    "nominee_relation": "Spouse",
                },
            )
            if resident and customer.full_name == "Ayesha Siddiqui" and customer.user_id is None:
                customer.user = resident
                customer.save(update_fields=["user"])

            sold = plot.status == Plot.Status.SOLD
            price = plot.price
            booking = Booking.objects.create(
                customer=customer,
                plot=plot,
                booking_date=add_months(today, -9 if sold else -4),
                total_price=price,
                discount=0,
                booking_amount=price * 5 // 100,
                down_payment=price * (45 if sold else 35) // 100,
                plan_type=Booking.PlanType.MONTHLY,
                interval_months=1,
                num_installments=6 if sold else 8,
                first_due_date=add_months(today, -8 if sold else -3),
                booked_by=seller,
            )
            installments = build_schedule(booking)

            # Fully paid for sold plots; for booked plots pay 2 or 3 and leave the rest pending/overdue.
            paid_count = len(installments) if sold else (2 if index % 2 == 0 else 3)
            for item in Installment.objects.filter(booking=booking).order_by("number")[:paid_count]:
                item.status = Installment.Status.PAID
                item.paid_amount = item.amount
                item.paid_on = item.due_date
                item.save(update_fields=["status", "paid_amount", "paid_on"])
            created += 1

        self.stdout.write(self.style.SUCCESS(f"Created {created} demo bookings ({Booking.objects.count()} total)."))
