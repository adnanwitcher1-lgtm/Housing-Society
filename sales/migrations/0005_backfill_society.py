from django.db import migrations


def backfill(apps, schema_editor):
    Society = apps.get_model("society", "Society")
    first = Society.objects.order_by("pk").values_list("pk", flat=True).first()
    if first is None:
        return
    Customer = apps.get_model("sales", "Customer")
    Booking = apps.get_model("sales", "Booking")
    for customer in Customer.objects.filter(society__isnull=True):
        booking = Booking.objects.filter(customer_id=customer.pk).select_related("plot__block__phase").first()
        sid = booking.plot.block.phase.society_id if booking else first
        Customer.objects.filter(pk=customer.pk).update(society_id=sid)


class Migration(migrations.Migration):
    dependencies = [("sales", "0004_customer_society_alter_customer_cnic_and_more"), ("society", "0002_plot_cost_price")]

    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
