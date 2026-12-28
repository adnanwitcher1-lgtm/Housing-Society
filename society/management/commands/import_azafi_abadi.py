"""Create the plots of Malik Lal Din Azafi Abadi from the drawn map.

    python manage.py import_azafi_abadi                 # add the plots (price 0)
    python manage.py import_azafi_abadi --rate 600000   # set price = rate per marla x size

Safe to run again: existing plots are not duplicated, and only the price of an AVAILABLE plot changes.
"""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from society.layout import load_layout
from society.models import Block, Phase, Plot, Society


class Command(BaseCommand):
    help = "Import the plots of Malik Lal Din Azafi Abadi."

    def add_arguments(self, parser):
        parser.add_argument("--rate", type=int, default=0, help="Price per marla in PKR")

    @transaction.atomic
    def handle(self, *args, rate, **options):
        layout = load_layout()
        society = Society.objects.filter(name__icontains=layout["society"]).order_by("pk").first()
        if not society:
            society = Society.objects.create(name="Malik Lal Din Azafi Abadi",
                                             address="Sultan Town, Narwala Road, Faisalabad")
        phases = Phase._base_manager.filter(society=society).order_by("pk")
        phase = phases.filter(name__icontains="malik").first() or phases.first()
        if not phase:
            phase = Phase._base_manager.create(society=society, name="Phase 1")
        blocks = Block._base_manager.filter(phase=phase)
        block = blocks.filter(name="Sultan Town").first() or blocks.filter(name__icontains="malik").first()
        if not block:
            block = Block._base_manager.create(phase=phase, name="Sultan Town")

        added = priced = 0
        for item in layout["plots"]:
            size = Decimal(item["marla"])
            plot = Plot._base_manager.filter(block__phase__society=society, plot_number=item["n"]).first()
            if not plot:
                Plot._base_manager.create(block=block, plot_number=item["n"], size_marla=size,
                                          dimensions=item["dim"], price=int(rate * size))
                added += 1
            elif not plot.dimensions and item["dim"] and plot.size_marla == size:
                plot.dimensions = item["dim"]
                plot.save(update_fields=["dimensions"])
            if plot and rate and plot.status == Plot.Status.AVAILABLE:
                plot.price = int(rate * plot.size_marla)
                plot.save(update_fields=["price"])
                priced += 1
        self.stdout.write(self.style.SUCCESS(f"{society.name}: {added} plots added, {priced} prices updated."))
