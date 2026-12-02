"""Fill the masters with what the app had built in: the programme's request form lists (version 3),
the proctor master sheet's expertise and roles, the proctor countries, and the request settings.

Hospitals and Meril contacts start from the requests already made. From here on the admin keeps
all of it on the dashboard's Masters tab; this runs once.
"""

from django.db import migrations

SKILLS = [('mitral', 'Mitral', 'Mitral cases'),
 ('mitral_repair', 'Mitral repair', ''),
 ('tricuspid', 'Tricuspid', 'Tricuspid cases'),
 ('pulmonary', 'Pulmonary', 'Pulmonary cases'),
 ('transfemoral', 'Transfemoral', ''),
 ('transcarotid', 'Transcarotid', ''),
 ('transsubclavian', 'Transsubclavian', 'Transaxillary'),
 ('alternative_access', 'Alternative access', ''),
 ('valve_in_valve', 'Valve-in-valve', 'ViV'),
 ('bicuspid', 'Bicuspid', ''),
 ('leaflet_modification', 'Leaflet modification', ''),
 ('ar', 'Aortic regurgitation', 'AR')]

ROLES = [('speaker', 'Speaker', ''),
 ('faculty', 'Faculty', ''),
 ('pi', 'PI', 'Principal investigator'),
 ('co_investigator', 'Co-investigator', 'Coinvestigator'),
 ('steering_committee', 'Steering committee', '')]

SERIES = [('myval1', 'Myval 1st generation', 'Myval 1, Myval first generation'),
 ('octacor', 'Octacor', ''),
 ('octapro', 'Octapro', ''),
 ('octapro_plus', 'Octapro Plus', 'Octapro+')]

VALVES = [('Aortic', None), ('Mitral', 'mitral'), ('Tricuspid', 'tricuspid'), ('Pulmonary', 'pulmonary')]

PATHOLOGIES = [('Aortic', 'AS', None, ''),
 ('Aortic', 'AR', 'ar', ''),
 ('Aortic', 'AS + AR', 'ar', ''),
 ('Aortic', 'Mixed', None, ''),
 ('Aortic', 'Not specified', None, 'details'),
 ('Mitral', 'MS', None, ''),
 ('Mitral', 'MR', None, ''),
 ('Mitral', 'MAC', None, ''),
 ('Mitral', 'Mixed', None, ''),
 ('Mitral', 'Not specified', None, 'details'),
 ('Tricuspid', 'TS', None, ''),
 ('Tricuspid', 'TR', None, ''),
 ('Tricuspid', 'Mixed', None, ''),
 ('Tricuspid', 'Not specified', None, 'details'),
 ('Pulmonary', 'PS', None, ''),
 ('Pulmonary', 'PR', None, ''),
 ('Pulmonary', 'Mixed', None, ''),
 ('Pulmonary', 'Not specified', None, 'details')]

PROCEDURES = [('Native', None, 'native'),
 ('ViV', 'valve_in_valve', 'viv'),
 ('ViR', 'valve_in_valve', 'viv'),
 ('TAV-in-TAV', 'valve_in_valve', 'viv')]

PRIOR_VALVES = ['Surgical', 'TAVI']

ACCESS = [('Transfemoral', 'transfemoral'),
 ('Transcarotid', 'transcarotid'),
 ('Transapical', 'alternative_access'),
 ('Transaxillary', 'transsubclavian')]

COMPLEXITY = [('Standard', None, 'standard'),
 ('XL', None, 'sizing'),
 ('XXL', None, 'sizing'),
 ('Bicuspid', 'bicuspid', ''),
 ('SESAME', 'leaflet_modification', ''),
 ('BATMAN', 'leaflet_modification', ''),
 ('Not specified', None, 'details')]

HOSPITAL_COUNTRIES = ['Afghanistan',
 'Albania',
 'Algeria',
 'Andorra',
 'Angola',
 'Argentina',
 'Armenia',
 'Australia',
 'Austria',
 'Azerbaijan',
 'Bahrain',
 'Bangladesh',
 'Belarus',
 'Belgium',
 'Bolivia',
 'Bosnia and Herzegovina',
 'Botswana',
 'Brazil',
 'Brunei',
 'Bulgaria',
 'Cambodia',
 'Cameroon',
 'Canada',
 'Chile',
 'China',
 'Colombia',
 'Costa Rica',
 'Croatia',
 'Cuba',
 'Cyprus',
 'Czechia',
 'Denmark',
 'Dominican Republic',
 'Ecuador',
 'Egypt',
 'El Salvador',
 'Estonia',
 'Ethiopia',
 'Finland',
 'France',
 'Georgia',
 'Germany',
 'Ghana',
 'Greece',
 'Guatemala',
 'Honduras',
 'Hong Kong SAR',
 'Hungary',
 'Iceland',
 'India',
 'Indonesia',
 'Iran',
 'Iraq',
 'Ireland',
 'Israel',
 'Italy',
 'Ivory Coast',
 'Jamaica',
 'Japan',
 'Jordan',
 'Kazakhstan',
 'Kenya',
 'Kuwait',
 'Kyrgyzstan',
 'Latvia',
 'Lebanon',
 'Libya',
 'Lithuania',
 'Luxembourg',
 'Macau SAR',
 'Malaysia',
 'Maldives',
 'Malta',
 'Mauritius',
 'Mexico',
 'Moldova',
 'Monaco',
 'Mongolia',
 'Montenegro',
 'Morocco',
 'Mozambique',
 'Myanmar',
 'Nepal',
 'Netherlands',
 'New Zealand',
 'Nigeria',
 'North Macedonia',
 'Norway',
 'Oman',
 'Pakistan',
 'Panama',
 'Paraguay',
 'Peru',
 'Philippines',
 'Poland',
 'Portugal',
 'Qatar',
 'Romania',
 'Russia',
 'Saudi Arabia',
 'Senegal',
 'Serbia',
 'Singapore',
 'Slovakia',
 'Slovenia',
 'South Africa',
 'South Korea',
 'Spain',
 'Sri Lanka',
 'Sudan',
 'Sweden',
 'Switzerland',
 'Syria',
 'Taiwan',
 'Tanzania',
 'Thailand',
 'Tunisia',
 'Türkiye',
 'Turkmenistan',
 'UAE',
 'UK',
 'USA',
 'Uganda',
 'Ukraine',
 'Uruguay',
 'Uzbekistan',
 'Venezuela',
 'Vietnam',
 'Yemen',
 'Zambia',
 'Zimbabwe']

PROCTOR_COUNTRIES = [('AL', 'Albania', 'Europe/Tirane', ''),
 ('AT', 'Austria', 'Europe/Vienna', ''),
 ('BE', 'Belgium', 'Europe/Brussels', ''),
 ('BA', 'Bosnia and Herzegovina', 'Europe/Sarajevo', 'bosnia'),
 ('BG', 'Bulgaria', 'Europe/Sofia', ''),
 ('HR', 'Croatia', 'Europe/Zagreb', ''),
 ('CY', 'Cyprus', 'Asia/Nicosia', ''),
 ('CZ', 'Czechia', 'Europe/Prague', 'czech republic'),
 ('DK', 'Denmark', 'Europe/Copenhagen', ''),
 ('EE', 'Estonia', 'Europe/Tallinn', ''),
 ('FI', 'Finland', 'Europe/Helsinki', ''),
 ('FR', 'France', 'Europe/Paris', ''),
 ('DE', 'Germany', 'Europe/Berlin', 'deutschland'),
 ('GR', 'Greece', 'Europe/Athens', 'hellas'),
 ('HU', 'Hungary', 'Europe/Budapest', ''),
 ('IS', 'Iceland', 'Atlantic/Reykjavik', ''),
 ('IE', 'Ireland', 'Europe/Dublin', ''),
 ('IT', 'Italy', 'Europe/Rome', 'italia'),
 ('LV', 'Latvia', 'Europe/Riga', ''),
 ('LT', 'Lithuania', 'Europe/Vilnius', ''),
 ('LU', 'Luxembourg', 'Europe/Luxembourg', ''),
 ('MT', 'Malta', 'Europe/Malta', ''),
 ('ME', 'Montenegro', 'Europe/Podgorica', ''),
 ('NL', 'Netherlands', 'Europe/Amsterdam', 'holland, the netherlands'),
 ('MK', 'North Macedonia', 'Europe/Skopje', 'macedonia'),
 ('NO', 'Norway', 'Europe/Oslo', ''),
 ('PL', 'Poland', 'Europe/Warsaw', 'polska'),
 ('PT', 'Portugal', 'Europe/Lisbon', ''),
 ('RO', 'Romania', 'Europe/Bucharest', ''),
 ('RS', 'Serbia', 'Europe/Belgrade', ''),
 ('SK', 'Slovakia', 'Europe/Bratislava', 'slovak republic'),
 ('SI', 'Slovenia', 'Europe/Ljubljana', ''),
 ('ES', 'Spain', 'Europe/Madrid', 'espana, españa'),
 ('SE', 'Sweden', 'Europe/Stockholm', ''),
 ('CH', 'Switzerland', 'Europe/Zurich', ''),
 ('TR', 'Turkey', 'Europe/Istanbul', 'turkiye, türkiye'),
 ('UA', 'Ukraine', 'Europe/Kyiv', ''),
 ('GB', 'United Kingdom', 'Europe/London', 'uk, great britain, britain, england, scotland, wales')]


def seed(apps, schema_editor):
    ListItem = apps.get_model("proctorship", "ListItem")
    ProctorCountry = apps.get_model("proctorship", "ProctorCountry")
    RequestSettings = apps.get_model("proctorship", "RequestSettings")
    Hospital = apps.get_model("proctorship", "Hospital")
    MerilContact = apps.get_model("proctorship", "MerilContact")
    Request = apps.get_model("proctorship", "ProctorshipRequest")

    def add(kind, name, n, **fields):
        return ListItem.objects.create(kind=kind, name=name, order=(n + 1) * 10, source="seed", **fields)

    skills = {code: add("skill", name, n, code=code, aliases=aliases) for n, (code, name, aliases) in enumerate(SKILLS)}
    for n, (code, name, aliases) in enumerate(ROLES):
        add("role", name, n, code=code, aliases=aliases)
    for n, (code, name, aliases) in enumerate(SERIES):
        add("series", name, n, code=code, aliases=aliases)
    for n, name in enumerate(HOSPITAL_COUNTRIES):
        add("country", name, n)
    for n, (name, skill) in enumerate(VALVES):
        add("valve", name, n, skill=skills.get(skill))
    for n, (valve, name, skill, behaviour) in enumerate(PATHOLOGIES):
        add("pathology", name, n, parent=valve, skill=skills.get(skill), behaviour=behaviour)
    for n, (name, skill, behaviour) in enumerate(PROCEDURES):
        add("procedure", name, n, skill=skills.get(skill), behaviour=behaviour)
    for n, name in enumerate(PRIOR_VALVES):
        add("prior_valve", name, n)
    for n, (name, skill) in enumerate(ACCESS):
        add("access", name, n, skill=skills.get(skill))
    for n, (name, skill, behaviour) in enumerate(COMPLEXITY):
        add("complexity", name, n, skill=skills.get(skill), behaviour=behaviour)

    for code, name, timezone, aliases in PROCTOR_COUNTRIES:
        ProctorCountry.objects.create(code=code, name=name, timezone=timezone, aliases=aliases)

    if not RequestSettings.objects.exists():
        RequestSettings.objects.create(reply_hours=24, test_mode=True)  # its inboxes: .env until set on Masters

    for req in Request.objects.order_by("-created_at"):
        if req.hospital and not Hospital.objects.filter(name__iexact=req.hospital, city__iexact=req.city).exists():
            Hospital.objects.create(name=req.hospital, city=req.city, country=req.country, source="request")
        for name, email, role in ((req.poc, req.poc_email, "is_poc"), (req.cs_name, req.cs_email, "is_cs")):
            if not name:
                continue
            contact = MerilContact.objects.filter(name__iexact=name).first()
            if contact is None:
                MerilContact.objects.create(name=name, email=email, source="request", **{role: True})
            else:
                setattr(contact, role, True)
                contact.email = contact.email or email
                contact.save()


def unseed(apps, schema_editor):
    for model in ("ListItem", "ProctorCountry", "RequestSettings", "Hospital", "MerilContact"):
        apps.get_model("proctorship", model).objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [("proctorship", "0004_masters")]

    operations = [migrations.RunPython(seed, unseed)]
