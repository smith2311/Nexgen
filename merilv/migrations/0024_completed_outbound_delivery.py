# Generated for the separate Complete Delivery step in outbound picking.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("merilv", "0023_bt_split_allocation"),
    ]

    operations = [
        migrations.CreateModel(
            name="CompletedOutboundDelivery",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("delivery_no", models.CharField(max_length=50)),
                ("completed_at", models.DateTimeField(auto_now_add=True)),
                (
                    "completed_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="merilv_completed_deliveries",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "session",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="completed_deliveries",
                        to="merilv.outboundsession",
                    ),
                ),
            ],
            options={
                "verbose_name": "Completed Outbound Delivery",
                "verbose_name_plural": "Completed Outbound Deliveries",
                "ordering": ["completed_at", "pk"],
            },
        ),
        migrations.AddConstraint(
            model_name="completedoutbounddelivery",
            constraint=models.UniqueConstraint(
                fields=("session", "delivery_no"),
                name="merilv_one_completion_per_delivery",
            ),
        ),
    ]
