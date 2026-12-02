from django.db import migrations, models


class Migration(migrations.Migration):
    """A proctor's second address, copied on every email to them — the master sheet gave two for one proctor."""

    dependencies = [
        ('proctorship', '0024_email_wording_5_nov'),
    ]

    operations = [
        migrations.AddField(
            model_name='proctor',
            name='email_cc',
            field=models.EmailField(blank=True, help_text='Copied on every email to the proctor', max_length=254,
                                    verbose_name='Also email'),
        ),
    ]
