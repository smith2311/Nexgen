"""
LOB from the All Order Dump's Matl Grp Desc. (agreed 13 Nov 2026).

* The E2E LOB Master now maps **Matl Grp Desc. → LOB** (it held Material
  Group codes, and the report no longer read it). The rows it had are
  retired; it is seeded with "Fetch LOB from All Dump - Matl Grp Desc.xlsx":
  59 descriptions, each with the LOB the file gives it most often.
* Every stored dashboard line is re-labelled: the LOB its Matl Grp Desc. maps
  to, else "Others" — replacing the Billing LOB master / allocation Category
  chain, which gave one description several LOBs.

The mapping and the rule are frozen here (a migration must not import code
that later changes); the master on the Settings page and services/lob.py are
the live copies.
"""
from django.db import migrations, models
from django.utils import timezone

OTHERS = "Others"
SEEDED_BY = "migration-0013"

# "Fetch LOB from All Dump - Matl Grp Desc.xlsx", as received on 13 Nov 2026.
LOB_BY_MATL_GRP_DESC = [
    ('FG-ABS Gelatin-Spong', 'Biosurgicals'), ('FG-Adhesive Wound', 'Biosurgicals'), ('FG-IUD-Copper T', 'IUD'),
    ('FG-IUD-Hormonal', 'IUD'), ('FG-HERNIA-FIXATION D', 'MESH'), ('FG-Mesh-Filaprop', 'MESH'),
    ('FG-Mesh-Hernia', 'MESH'), ('FG-Surgical Sut. Kit', 'MESH'), ('FG-Energy Device', 'Mechanical Device'),
    ('FG-IN.RL-Curved St.', 'Mechanical Device'), ('FG-IN.RL-Endo Cut', 'Mechanical Device'),
    ('FG-IN.RL-Linear St.', 'Mechanical Device'), ('FG-IN.RL-LinearST-DL', 'Mechanical Device'),
    ('FG-IN.RL-Liner Cut', 'Mechanical Device'), ('FG-IN.RL-LinerCut-Pr', 'Mechanical Device'),
    ('FG-IN.ST-CircularSt.', 'Mechanical Device'), ('FG-IN.ST-PPH', 'Mechanical Device'),
    ('FG-IN.ST-Skin St.', 'Mechanical Device'), ('FG-INhouse Endo Cutt', 'Mechanical Device'),
    ('FG-INhouse Ligation', 'Mechanical Device'), ('FG-INhouse Linear Cu', 'Mechanical Device'),
    ('FG-INhouse Linear St', 'Mechanical Device'), ('FG-INhouse Skin Stap', 'Mechanical Device'),
    ('FG-INhouse Trocar', 'Mechanical Device'), ('FG-OEM ST-Dis.Trocar', 'Mechanical Device'),
    ('FG-OEM ST-Endo Cut', 'Mechanical Device'), ('FG-OEM ST-LinearCT-D', 'Mechanical Device'),
    ('FG-OEM ST-LinearCut', 'Mechanical Device'), ('FG-OEM ST-LinearST', 'Mechanical Device'),
    ('FG-OEM ST-LinearST-D', 'Mechanical Device'), ('FG-Stylet 304V', 'Mechanical Device'),
    ('Fiinshed Good-Clutch', 'Mechanical Device'), ('TRD MAT Liga Clip', 'Mechanical Device'),
    ('FG-AB-Nat-Merisoft-C', 'Suture'), ('FG-AB-Nat-Merisoft-P', 'Suture'), ('FG-AB-ORC-Hemostat', 'Suture'),
    ('FG-AB-Syn-Filaxyn', 'Suture'), ('FG-AB-Syn-FLP P', 'Suture'), ('FG-AB-Syn-Megasorb-N', 'Suture'),
    ('FG-AB-Syn-Megasorb-P', 'Suture'), ('FG-AB-Syn-Megasorb-R', 'Suture'), ('FG-AB-Syn-Mitsu-N', 'Suture'),
    ('FG-AB-Syn-Mitsu-P', 'Suture'), ('FG-AB-Syn-Mitsu-R', 'Suture'), ('FG-AB-Syn-Monoril', 'Suture'),
    ('FG-Melic', 'Suture'), ('FG-NB-Nat-Filasilk', 'Suture'), ('FG-NB-Nat-Meristeel', 'Suture'),
    ('FG-NB-Other-Bonewax', 'Suture'), ('FG-NB-Other-UCT', 'Suture'), ('FG-NB-Syn-Filamide', 'Suture'),
    ('FG-NB-Syn-Filapledge', 'Suture'), ('FG-NB-Syn-Filaprop', 'Suture'), ('FG-NB-Syn-MericronXL', 'Suture'),
    ('FG-NB-Syn-Pacing Wir', 'Suture'), ('FG-Non AB Silk', 'Suture'), ('Material group 1', 'Suture'),
    ('SF-Gamma-Common', 'Suture'), ('TM-Energy Device', 'Suture'),
]


def _k(value):
    return "" if value is None else " ".join(str(value).split()).casefold()


def _matl_grp_desc(raw):
    for key, value in (raw or {}).items():
        if "".join(ch for ch in str(key).lower() if ch.isalnum()) == "matlgrpdesc" and value not in (None, ""):
            return str(value)
    return ""


def _pick(lobs):
    if not lobs:
        return None
    real = sorted(lob for lob in lobs if lob and lob != OTHERS)
    return real[0] if real else OTHERS


def seed(apps):
    LobMaster = apps.get_model("export_e2c", "LobMaster")
    now = timezone.now()
    LobMaster.objects.filter(is_deleted=False).update(
        is_deleted=True, deleted_by=SEEDED_BY, deleted_at=now, updated_by=SEEDED_BY)
    LobMaster.objects.bulk_create([
        LobMaster(matl_grp_desc=desc, lob=lob, created_by=SEEDED_BY, updated_by=SEEDED_BY)
        for desc, lob in LOB_BY_MATL_GRP_DESC])


def reapply(apps):
    AllOrder = apps.get_model("export_e2c", "AllOrder")
    Order = apps.get_model("export_e2c", "E2EOrder")
    Run = apps.get_model("export_e2c", "E2ERun")
    by_desc = {_k(desc): lob for desc, lob in LOB_BY_MATL_GRP_DESC}
    by_upload = {}                    # dashboards built from the same dump read it once
    for run in Run.objects.all():
        by_line = by_upload.get(run.orders_upload_id)
        if by_line is None:
            by_line = by_upload[run.orders_upload_id] = {}
            for so, mat, name, raw in (AllOrder.objects.filter(upload_id=run.orders_upload_id, is_deleted=False)
                                       .values_list("sales_document", "material", "sold_to_name", "raw")
                                       .iterator(chunk_size=2000)):
                key = (_k(so), _k(mat), _k(name))
                by_line.setdefault(key, set()).add(by_desc.get(_k(_matl_grp_desc(raw)), OTHERS))
        batch = []
        for line in Order.objects.filter(run=run).only("pk", "order_number", "sap_code", "sold_to_name", "lob") \
                .iterator(chunk_size=2000):
            lob = _pick(by_line.get((_k(line.order_number), _k(line.sap_code), _k(line.sold_to_name)), set()))
            if lob is not None and lob != line.lob:
                line.lob = lob
                batch.append(line)
            if len(batch) >= 2000:
                Order.objects.bulk_update(batch, ["lob"])
                batch = []
        if batch:
            Order.objects.bulk_update(batch, ["lob"])


def forwards(apps, schema_editor):
    seed(apps)
    reapply(apps)


class Migration(migrations.Migration):

    dependencies = [
        ("export_e2c", "0012_pfi_qty_latest_pfi"),
    ]

    operations = [
        migrations.RenameField(model_name="lobmaster", old_name="material_group", new_name="matl_grp_desc"),
        migrations.AlterField(
            model_name="lobmaster",
            name="matl_grp_desc",
            field=models.CharField(db_index=True, max_length=120),
        ),
        migrations.AlterModelOptions(
            name="lobmaster",
            options={"ordering": ["matl_grp_desc"], "verbose_name": "LOB Mapping",
                     "verbose_name_plural": "LOB Master"},
        ),
        # Not reversible in data: the old LOBs are not kept.
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
