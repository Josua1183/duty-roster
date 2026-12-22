import uuid

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("absences", "0004_populate_replacement_tokens")]

    operations = [
        migrations.AlterField(
            model_name="replacementrequest",
            name="token",
            field=models.UUIDField(default=uuid.uuid4, unique=True, editable=False),
        ),
    ]
