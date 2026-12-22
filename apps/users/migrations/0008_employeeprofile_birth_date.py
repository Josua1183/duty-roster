from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("users", "0007_employeeprofile_annual_vacation_days_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="employeeprofile",
            name="birth_date",
            field=models.DateField(blank=True, null=True, verbose_name="Geburtsdatum"),
        ),
    ]
