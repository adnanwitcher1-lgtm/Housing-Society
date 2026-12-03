from django.db import migrations


def backfill(apps, schema_editor):
    Society = apps.get_model("society", "Society")
    first = Society.objects.order_by("pk").values_list("pk", flat=True).first()
    if first is None:
        return
    for label in ("documents.SocietyDocument",):
        app, model = label.split(".")
        apps.get_model(app, model).objects.filter(society__isnull=True).update(society_id=first)


class Migration(migrations.Migration):
    dependencies = [("documents", "0003_societydocument_society"), ("society", "0002_plot_cost_price")]

    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
