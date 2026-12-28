"""Turn the old "Azan Villas" society into Malik Lal Din Azafi Abadi, keeping every record where it is.

    python manage.py use_malik_lal_din            # only shows what would happen
    python manage.py use_malik_lal_din --apply    # does it

Customers, bookings, payments and vouchers stay with their society; only its name and details change.
The empty society made earlier by import_azafi_abadi is removed and its plots are added to the old one.
"""
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import User
from society.models import Block, Phase, Plot, Society
from society.setup_views import _usage

NAME = "Malik Lal Din Azafi Abadi"
ADDRESS = "Narwala Road Chakira Stop Prokiya Wala Road, Sultan Town, Faisalabad - Pakistan"
PHONE = "0326-5660009 / 0327-5660009"


class Command(BaseCommand):
    help = "Rename the old society to Malik Lal Din Azafi Abadi and drop the empty duplicate."

    def add_arguments(self, parser):
        parser.add_argument("--old", default="azan", help="Part of the old society's name")
        parser.add_argument("--apply", action="store_true", help="Make the changes (otherwise only a report)")

    def describe(self, society):
        usage = _usage(society)
        self.stdout.write(f"  [{society.pk}] {society.name}: " + ", ".join(f"{k}={v}" for k, v in usage.items()))
        for block in Block._base_manager.filter(phase__society=society).select_related("phase"):
            numbers = list(Plot._base_manager.filter(block=block).values_list("plot_number", flat=True))
            sample = ", ".join(sorted(numbers)[:8])
            self.stdout.write(f"       {block.phase.name} / {block.name}: {len(numbers)} plots ({sample})")

    @transaction.atomic
    def handle(self, *args, old, apply, **options):
        self.stdout.write("Societies now:")
        for society in Society.objects.order_by("pk"):
            self.describe(society)
        matches = list(Society.objects.filter(name__icontains=old))
        if len(matches) != 1:
            raise CommandError(f'{len(matches)} societies match "{old}"; exactly one is needed. Use --old "name".')
        target = matches[0]

        duplicates = list(Society.objects.filter(name__icontains="malik lal").exclude(pk=target.pk))
        for extra in duplicates:
            usage = _usage(extra)
            used = {k: v for k, v in usage.items() if v and k not in ("phases", "plots")}
            busy = Plot._base_manager.filter(block__phase__society=extra, bookings__isnull=False).exists()
            if used or busy:
                raise CommandError(f"{extra.name} [{extra.pk}] already has records ({used or 'bookings'}). Nothing changed.")

        self.stdout.write(f'\nPlan: rename [{target.pk}] "{target.name}" to "{NAME}"'
                          + "".join(f"; remove empty [{d.pk}]" for d in duplicates) + "; add missing map plots.")
        if not apply:
            self.stdout.write("Nothing changed. Run again with --apply to do it.")
            return

        for extra in duplicates:
            for user in User.objects.filter(societies=extra):
                user.societies.add(target)
            Plot._base_manager.filter(block__phase__society=extra).delete()
            Block._base_manager.filter(phase__society=extra).delete()
            Phase._base_manager.filter(society=extra).delete()
            extra.delete()

        target.name, target.address, target.phone, target.email = NAME, ADDRESS, PHONE, ""
        target.logo = ""          # the site's own logo (static/images/logo.jpg) is printed
        target.save()
        call_command("import_azafi_abadi", stdout=self.stdout)
        self.stdout.write(self.style.SUCCESS("Done."))
