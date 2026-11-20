"""Listing.search_text: the folded title, description, address and city that keyword filters
search (apps/personal/queries.py). Adds the column and fills it for every existing row.

The backfill only writes search_text: it never deletes or changes anything else, and its
reverse is a no-op (the column itself is dropped by reversing AddField)."""

from django.db import migrations, models

from apps.listings.models import build_search_text

BATCH_SIZE = 500


def fill_search_text(apps, schema_editor) -> None:
    Listing = apps.get_model("listings", "Listing")
    rows = Listing.objects.only("pk", "title", "description", "address_raw", "city").order_by("pk")
    batch = []
    for row in rows.iterator(chunk_size=BATCH_SIZE):
        row.search_text = build_search_text(row.title, row.description, row.address_raw, row.city)
        batch.append(row)
        if len(batch) >= BATCH_SIZE:
            Listing.objects.bulk_update(batch, ["search_text"])
            batch = []
    if batch:
        Listing.objects.bulk_update(batch, ["search_text"])


class Migration(migrations.Migration):
    dependencies = [
        ("listings", "0008_improvements_schema"),
    ]

    operations = [
        migrations.AddField(
            model_name="listing",
            name="search_text",
            field=models.TextField(blank=True, default="", verbose_name="Paieškos tekstas"),
        ),
        migrations.RunPython(fill_search_text, migrations.RunPython.noop),
    ]
