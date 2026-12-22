import uuid

from django.db import migrations


def populate_tokens(apps, schema_editor):
    ReplacementRequest = apps.get_model("absences", "ReplacementRequest")
    for item in ReplacementRequest.objects.filter(token__isnull=True).iterator():
        item.token = uuid.uuid4()
        item.save(update_fields=["token"])


class Migration(migrations.Migration):
    atomic = False

    dependencies = [("absences", "0003_remove_openshiftgap_unique_gap_roster_date_employee_and_more")]

    operations = [migrations.RunPython(populate_tokens, migrations.RunPython.noop)]
