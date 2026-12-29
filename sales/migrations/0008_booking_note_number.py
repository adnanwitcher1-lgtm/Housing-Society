from django.db import migrations, models
from django.db.models import Sum


def mark_fully_paid_sold(apps, schema_editor):
    """Plots of bookings that were already paid in full move from Booked to Sold."""
    Booking = apps.get_model("sales", "Booking")
    Installment = apps.get_model("sales", "Installment")
    Plot = apps.get_model("society", "Plot")
    for booking in Booking._base_manager.filter(status="confirmed"):
        paid = Installment._base_manager.filter(booking=booking).aggregate(t=Sum("paid_amount"))["t"] or 0
        if booking.total_price - booking.discount - booking.booking_amount - booking.down_payment - paid <= 0:
            Plot._base_manager.filter(pk=booking.plot_id, status="booked").update(status="sold")


class Migration(migrations.Migration):

    dependencies = [("sales", "0007_customer_nominee_cnic_document_payment_voucher_no"), ("society", "0003_plot_dimensions_society_logo")]

    operations = [
        migrations.AddField(
            model_name="booking",
            name="note_number",
            field=models.CharField(blank=True, help_text="Serial number of the currency note attached to this file, e.g. CLN5652212", max_length=20, verbose_name="Currency note number (CODE #)"),
        ),
        migrations.RunPython(mark_fully_paid_sold, migrations.RunPython.noop),
    ]
