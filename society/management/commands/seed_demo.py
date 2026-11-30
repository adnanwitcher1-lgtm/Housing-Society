from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from society.models import Block, Phase, Plot, Society

LAC = 100_000

# plot_number, block, marla, category, price(lac), status, owner
PLOTS = [
    ("A-101", "Block A", 5, "residential", 45.0, "sold", "Muhammad Tariq Mahmood"),
    ("A-102", "Block A", 5, "residential", 45.0, "booked", "Ayesha Siddiqui"),
    ("A-103", "Block A", 5, "residential", 46.5, "available", ""),
    ("A-104", "Block A", 5, "residential", 46.5, "available", ""),
    ("A-105", "Block A", 10, "residential", 85.0, "booked", "Dr. Kamran Yousaf"),
    ("A-106", "Block A", 10, "residential", 85.0, "reserved", "Sheikh Bilal Ahmed (Token)"),
    ("A-107", "Block A", 10, "residential", 88.0, "available", ""),
    ("A-108", "Block A", 10, "residential", 88.0, "sold", "Zainab Fatima"),
    ("B-201", "Block B", 4, "commercial", 120.0, "available", ""),
    ("B-202", "Block B", 4, "commercial", 125.0, "available", ""),
    ("B-203", "Block B", 20, "residential", 160.0, "booked", "Hamza Tariq"),
    ("B-204", "Block B", 20, "residential", 165.0, "booked", "Rana Adeel Akhtar"),
    ("B-205", "Block B", 10, "residential", 90.0, "sold", "Bilal Saeed"),
    ("B-206", "Block B", 10, "residential", 90.0, "available", ""),
    ("B-207", "Block B", 5, "residential", 47.0, "sold", "Imran Sheikh"),
    ("B-208", "Block B", 5, "residential", 47.0, "reserved", "Nadia Perveen (Token)"),
]

# username, first, last, role
USERS = [
    ("superadmin", "Super", "Admin", "super_admin"),
    ("societyadmin", "Society", "Admin", "society_admin"),
    ("accountant", "Fatima", "Noor", "accountant"),
    ("salesmanager", "Bilal", "Ahmed", "sales_manager"),
    ("sara", "Sara", "Khan", "sales_executive"),
    ("ali", "Ali", "Raza", "sales_executive"),
    ("reception", "Hina", "Malik", "receptionist"),
    ("guard", "Rashid", "Mehmood", "security_guard"),
    ("maintenance", "Umer", "Farooq", "maintenance_staff"),
    ("resident", "Ayesha", "Siddiqui", "resident"),
]


class Command(BaseCommand):
    help = "Create demo society, plots and one user per role (safe to run again)."

    def handle(self, *args, **options):
        society, _ = Society.objects.get_or_create(
            name="Azan Villas",
            defaults={
                "address": "Canal Road, Faisalabad",
                "registration_no": "FDA/REG/2024/884",
                "phone": "+92 41 1234567",
                "email": "info@azanvillas.example",
                "rules": "Construction within 2 years of possession. No commercial activity in residential blocks.",
            },
        )
        phase, _ = Phase.objects.get_or_create(society=society, name="Phase 1")
        blocks = {}
        for name in ("Block A", "Block B"):
            blocks[name], _ = Block.objects.get_or_create(phase=phase, name=name)

        for number, block, marla, category, price, status, owner in PLOTS:
            Plot.objects.update_or_create(
                block=blocks[block],
                plot_number=number,
                defaults={
                    "size_marla": Decimal(marla),
                    "category": category,
                    "price": int(price * LAC),
                    "status": status,
                    "owner_name": owner,
                    "location": "Main boulevard" if number.endswith(("01", "08")) else "",
                },
            )

        User = get_user_model()
        for username, first, last, role in USERS:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"first_name": first, "last_name": last, "role": role},
            )
            if created:
                user.set_password("demo12345")
                if role == "super_admin":
                    user.is_staff = True
                    user.is_superuser = True
                user.save()

        self.stdout.write(self.style.SUCCESS(
            f"Seeded {Plot.objects.count()} plots and {User.objects.count()} users. "
            "Demo password for every user: demo12345"
        ))
