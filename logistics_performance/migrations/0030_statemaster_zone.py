from django.db import migrations, models
from django.db.models import Count


# Fallback only, used for a state the Location Master has no rows for. A zone
# is assigned from here only if that zone already exists in the Zone Master,
# so this migration never invents a zone the business does not use.
STANDARD_ZONES = {
    'North': [
        'Delhi', 'New Delhi', 'Haryana', 'Punjab', 'Himachal Pradesh',
        'Jammu and Kashmir', 'Jammu & Kashmir', 'Ladakh', 'Uttarakhand',
        'Uttar Pradesh', 'Chandigarh', 'Rajasthan',
    ],
    'West': [
        'Gujarat', 'Maharashtra', 'Goa', 'Dadra and Nagar Haveli',
        'Daman and Diu', 'Dadra and Nagar Haveli and Daman and Diu',
    ],
    'South': [
        'Karnataka', 'Kerala', 'Tamil Nadu', 'Andhra Pradesh', 'Telangana',
        'Puducherry', 'Pondicherry', 'Lakshadweep',
        'Andaman and Nicobar Islands', 'Andaman & Nicobar Islands',
    ],
    'East': [
        'West Bengal', 'Odisha', 'Orissa', 'Bihar', 'Jharkhand', 'Assam',
        'Sikkim', 'Arunachal Pradesh', 'Nagaland', 'Manipur', 'Mizoram',
        'Tripura', 'Meghalaya',
    ],
    'Central': ['Madhya Pradesh', 'Chhattisgarh'],
}


def fill_state_zones(apps, schema_editor):
    """
    Give each existing state a zone, from what the data already says.

    The first choice is the zone the Location Master uses most often for the
    state — that is the company's own mapping, as entered so far. The
    standard table above is used only where the Location Master has nothing.
    A state with neither stays blank, which leaves Location rows for it
    exactly as they behave today (the row's own zone is used).
    """
    StateMaster = apps.get_model('logistics_performance', 'StateMaster')
    ZoneMaster = apps.get_model('logistics_performance', 'ZoneMaster')
    PincodeMaster = apps.get_model('logistics_performance', 'PincodeMaster')

    zones = {
        (z or '').strip().lower(): z.strip()
        for z in ZoneMaster.objects.filter(is_deleted=False)
        .values_list('zone', flat=True) if z and z.strip()
    }
    if not zones:
        return

    from_data = {}
    best = {}
    for row in (PincodeMaster.objects.filter(is_deleted=False)
                .values('state', 'zone').annotate(n=Count('id'))):
        st = (row['state'] or '').strip().lower()
        zn = (row['zone'] or '').strip().lower()
        if not st or zn not in zones:
            continue
        if row['n'] > best.get(st, 0):
            best[st] = row['n']
            from_data[st] = zones[zn]

    standard = {}
    for zone, states in STANDARD_ZONES.items():
        if zone.lower() in zones:
            for s in states:
                standard[s.lower()] = zones[zone.lower()]

    for obj in StateMaster.objects.filter(is_deleted=False, zone=''):
        key = (obj.state or '').strip().lower()
        zone = from_data.get(key) or standard.get(key)
        if zone:
            obj.zone = zone
            obj.save(update_fields=['zone'])


class Migration(migrations.Migration):
    """State Master becomes the State & Zone Master: each state carries its
    zone, which Location Master rows then take from their state."""

    dependencies = [
        ("logistics_performance", "0029_alter_logisticsperformance_billed_qty"),
    ]

    operations = [
        migrations.AddField(
            model_name='statemaster',
            name='zone',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AlterModelOptions(
            name='statemaster',
            options={
                'ordering': ['state'],
                'verbose_name': 'State & Zone Master',
                'verbose_name_plural': 'State & Zone Masters',
            },
        ),
        migrations.RunPython(fill_state_zones, migrations.RunPython.noop),
    ]
