from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("accounts", "0003_rolepermission")]

    operations = [
        migrations.AddField(
            model_name="user",
            name="can_change_plot",
            field=models.BooleanField(default=False, help_text="Given to one or two trusted people. Super Admin can always do it.", verbose_name="May change the plot of a booking"),
        ),
    ]
