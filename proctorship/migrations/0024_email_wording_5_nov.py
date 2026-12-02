from django.db import migrations, models


class Migration(migrations.Migration):
    """The emails Xavier added on 5 Nov: a reminder for an unanswered feedback form, the approvers told when a
    tentative proctor's confirm-by date passes, and the quarterly calendar check."""

    dependencies = [
        ('proctorship', '0023_already_accepted_and_dropping_out'),
    ]

    operations = [
        migrations.AddField(
            model_name='followup',
            name='reminded_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='offer',
            name='confirm_by_alerted_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='proctor',
            name='calendar_check_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
