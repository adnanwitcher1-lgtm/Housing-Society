from django.core.management.base import BaseCommand

from society.models import Plot


class Command(BaseCommand):
    help = "Demo only: give every plot with no cost price a cost of 70% of its list price."

    def handle(self, *args, **options):
        count = 0
        for plot in Plot.objects.filter(cost_price=0):
            plot.cost_price = round(plot.price * 0.7)
            plot.save(update_fields=["cost_price"])
            count += 1
        self.stdout.write(self.style.SUCCESS(f"Cost price set on {count} plot(s)."))
