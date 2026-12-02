from django.core.validators import RegexValidator
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payment_tracker", "0003_fx_cache_and_service_provider"),
    ]

    operations = [
        migrations.CreateModel(
            name="CountryCurrency",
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
                ("country_name", models.CharField(max_length=150, unique=True)),
                (
                    "country_code",
                    models.CharField(
                        blank=True,
                        max_length=2,
                        validators=[RegexValidator(r"^[A-Z]{2}$", "Use a two-letter ISO country code.")],
                    ),
                ),
                ("currency_name", models.CharField(max_length=100)),
                (
                    "currency_code",
                    models.CharField(
                        max_length=3,
                        validators=[RegexValidator(r"^[A-Z]{3}$", "Use a three-letter ISO currency code.")],
                    ),
                ),
                ("currency_symbol", models.CharField(max_length=10)),
                ("is_active", models.BooleanField(default=True)),
            ],
            options={
                "verbose_name": "country and currency",
                "verbose_name_plural": "country and currency",
                "ordering": ["country_name"],
            },
        ),
    ]
