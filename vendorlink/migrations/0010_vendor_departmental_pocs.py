from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("vendorlink", "0009_zoom_meeting")]

    operations = [
        migrations.AddField(
            model_name="vendorregistration",
            name="departmental_pocs",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.CreateModel(
            name="VendorPOC",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=150)),
                ("department", models.CharField(max_length=120)),
                ("email", models.EmailField(max_length=254)),
                ("phone", models.CharField(blank=True, max_length=40)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("vendor", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="departmental_pocs", to="vendorlink.vendor")),
            ],
            options={"ordering": ["department", "name"], "verbose_name": "Vendor departmental POC", "verbose_name_plural": "Vendor departmental POCs"},
        ),
    ]
