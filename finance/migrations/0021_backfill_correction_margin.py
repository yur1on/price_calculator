from django.db import migrations
from django.db.models import F


def backfill(apps, schema_editor):
    apps.get_model("finance", "IssuedPriceCorrection").objects.update(margin_delta=F("new_price") - F("old_price"))


class Migration(migrations.Migration):
    dependencies = [("finance", "0020_issuedpricecorrection_margin_delta_orderannulment")]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
