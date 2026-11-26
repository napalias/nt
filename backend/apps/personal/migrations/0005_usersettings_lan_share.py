from django.db import migrations, models


class Migration(migrations.Migration):
    """Sharing with devices on the home Wi-Fi: two new columns, nothing changed or removed."""

    dependencies = [
        ("personal", "0004_listingmark_hidden_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="usersettings",
            name="lan_share_enabled",
            field=models.BooleanField(
                default=False, verbose_name="Bendrinti namų Wi-Fi įrenginiams"
            ),
        ),
        migrations.AddField(
            model_name="usersettings",
            name="lan_share_token",
            field=models.CharField(
                blank=True,
                default="",
                max_length=64,
                verbose_name="Namų tinklo prisijungimo raktas",
            ),
        ),
    ]
