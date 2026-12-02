"""The Proctoring Tracker's hospitals and clinical specialists, as the form's lists (Vishesh's form update, 18 Nov).

Vishesh's updated forms offer type-ahead on Hospital and on the clinical specialist, seeded from the tracker:
73 hospitals and 43 clinical specialists. Here they join Masters — Hospitals, and Meril team as clinical
specialists — so the request form and the case feedback offer them, spelled one way.

  • A hospital already on the list (the same name, any city) is left as it is. The tracker gives names only, so
    the city and country are filled in on the request the first time, as for any hospital without them.
  • A clinical specialist already on the Meril team (the same name) gains the role; a new one comes without an
    email, which the first request naming them gives (the rule of 13 Nov).
  • The tracker's "Federica Sibella Riccardo Orlando" is two people, kept as two.

A database with no proctors (the tests, the CI smoke run, a new install) is left as it is, as in 0026.
Historical models only; nobody is emailed.
"""

from django.db import migrations

HOSPITALS = [
    'Abdelrahmen Mami Hospital, Tunis', 'Alfred Hospital', 'Ancona University Hospital',
    'ASST Papa Giovanni XXIII', 'AZ St Jan', 'Azienda Ospedaliera San Giuseppe Moscati',
    'CCN (Centre Cardiologique du Nord)', 'Centre Cardio Thoracique de Monaco', 'CHU Bichat',
    'CHU Bordeaux', 'CHU de Brest (La Cavalle Blanche)', 'CHU de Dijon', 'CHU de la Réunion',
    'CHU de Liège', 'CHU de Nancy', 'CHU de Rouen', 'CHU Félix Guyon', 'CHU Gabriel Montpied',
    'CHU La Timone', 'CHUV', 'CHUV_Lausanne University Hospital', 'Clinic Kara',
    'Clinique Arnault Tzanck', 'Essex Cardiothoracic Centre', 'Freeman', 'Grand Hopital de Charleroi',
    'Harefield Hospital', 'HCL (Hopital civil de Lyon)', 'HFR Fribourg - Hôpital cantonal',
    'Hopital Henri Mondor', 'Hopital Jacques Cartier', 'Hopital Saint Joseph', 'Hospital CUF Tejo',
    'Hospital Torrecárdenas', 'Hospital Univ. Asturias', 'Hôpital de La Tour', 'IKVB Dedinje',
    'IKVB Vojvodina', 'Institut Arnault Tzanck', 'John Hunter Hospital', 'Kerckhoff Klinik',
    'Kings College Hospital', 'Klinik Beau', 'Klinik für Innere Medizin III Innsbruck',
    'Klinik Oberwart', 'Klinikum Stuttgart', 'Lake Macquarie Hospital', 'Leeds General Infirmary',
    'LHSC', 'Marie Lannelongue', 'Montreal Heart Institute', 'MÜK Bogenhausen',
    'Nottingham City Hospital', 'Ospedale Generale Regionale F. Miulli', 'Ospedale San Bortolo',
    'Papworth Hospital', 'Potenza San Carlo Hospital', 'Prince Charles Hospital',
    'Sahloul Hospital, Sousse', 'Saint John Regional Hospital', 'Saint Luc UCL', 'St Barts',
    'St Vincents Public Melbourne', "St. George's Hospital", 'Sunnybrook Hospital',
    'Trillium Health Partners', 'University Clinic Bonn', 'University Clinical Center Serbia',
    'University Clinical Hospital (USK Opole)', 'UZ Brussels', 'UZ Gent',
    'Waterloo Regional Health Network', 'Westpfalz-Klinikum',
]
SPECIALISTS = [
    'Abraham Avellaneda Cruz', 'Adrian Hulak', 'Alex Moncada', 'Alphons Vanierland', 'Andrea Anceschi',
    'Andrea Galasso', 'Andrea Tantalo', 'Arne Langenkamp', 'Assia Melka', 'Basil Babu', 'Benjamin Olden',
    'Bertrand Cases', 'Candice Ranieri', 'Cédric Michel', 'Enzo Bartilla', 'Federica Sibella',
    'Florian Bechtel', 'Giulia Iaccarino', 'Gregory Whitwhamm', 'Helena Schlecht', 'Hendrik Jan Bakker',
    'Ilse Bohez', 'Janet Tang', 'Jose Pereira', 'Joseline Totzauer', 'Kamleshwar Parab',
    'Katarzyna Zytek', 'Luca Agnello', 'Lúcia Ferreira', 'Mayuresh Patil', 'Megan Luengo',
    'Miguel Angel Benítez', 'Nathalie Leveque', 'Petar Mardesic', 'Peter Fiegl', 'Punit Gupta',
    'Riccardo Orlando', 'Salvatore Teriapopolo', 'Shauna Caffrey', 'Sonia Perri', 'Sophia Artus',
    'Tatjana Ruppert', 'Vishesh Rohatgi', 'Walid Ben dhaou',
]


def load(apps, schema_editor):
    Proctor = apps.get_model("proctorship", "Proctor")
    Hospital = apps.get_model("proctorship", "Hospital")
    MerilContact = apps.get_model("proctorship", "MerilContact")
    if not Proctor.objects.exists():
        return  # a fresh database

    hospitals = 0
    for name in HOSPITALS:
        if not Hospital.objects.filter(name__iexact=name).exists():
            Hospital.objects.create(name=name, source="seed")
            hospitals += 1
    added = gained = 0
    for name in SPECIALISTS:
        contact = MerilContact.objects.filter(name__iexact=name).first()
        if contact is None:
            MerilContact.objects.create(name=name, is_cs=True, source="seed")
            added += 1
        elif not contact.is_cs or contact.needs_approval:
            if contact.needs_approval:  # typed on a request, waiting: the tracker confirms them
                contact.needs_approval, contact.active = False, True
            contact.is_cs = True
            contact.save()
            gained += 1
    print(f"\n  proctorship: {hospitals} of the tracker's {len(HOSPITALS)} hospitals added; clinical specialists "
          f"{added} added, {gained} already on the team marked as one")


class Migration(migrations.Migration):

    dependencies = [
        ('proctorship', '0027_proctor_poc_emails'),
    ]

    operations = [
        migrations.RunPython(load, migrations.RunPython.noop),
    ]
