import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


def backfill_default_building(apps, schema_editor):
    Building = apps.get_model('warehouse_inspection', 'WarehouseInspectionBuilding')
    Condition = apps.get_model('warehouse_inspection', 'ConditionCategory')
    Floor = apps.get_model('warehouse_inspection', 'WarehouseInspectionFloor')
    Submission = apps.get_model('warehouse_inspection', 'WarehouseInspectionSubmission')

    building, _ = Building.objects.get_or_create(
        building_name='Warehouse 1',
        defaults={'building_order': 1, 'is_active': True},
    )
    Condition.objects.filter(building__isnull=True).update(building=building)
    Floor.objects.filter(building__isnull=True).update(building=building)
    for submission in Submission.objects.filter(building__isnull=True).select_related('condition_category'):
        submission.building_id = getattr(submission.condition_category, 'building_id', None) or building.building_id
        submission.save(update_fields=['building'])


def create_warehouse_inspection_role_groups(apps, schema_editor):
    Group = apps.get_model('auth', 'Group')
    for group_name in ('Warehouse Inspection Admin', 'Warehouse Inspection User'):
        Group.objects.get_or_create(name=group_name)


APP_LABEL = 'warehouse_inspection'

USER_MODEL_PERMS = [
    ('warehouseinspectionbuilding',         ['view']),
    ('conditioncategory',                   ['view']),
    ('warehouseinspectioncheckpoint',       ['view']),
    ('warehouseinspectionfloor',            ['view']),
    ('warehouseinspectionfloorassignment',  ['view']),
    ('warehouseinspectionsubmission',       ['add', 'view']),
    ('warehouseinspectionresponse',         ['add', 'view']),
    ('warehouseinspectionsecondsubmission', ['add', 'view']),
    ('warehouseinspectionsecondresponse',   ['add', 'view']),
]

ADMIN_MODEL_PERMS = [
    (model, ['add', 'change', 'delete', 'view'])
    for model in [
        'warehouseinspectionbuilding',
        'conditioncategory',
        'warehouseinspectioncheckpoint',
        'warehouseinspectionfloor',
        'warehouseinspectionfloorassignment',
        'warehouseinspectionsubmission',
        'warehouseinspectionresponse',
        'warehouseinspectionsecondsubmission',
        'warehouseinspectionsecondresponse',
    ]
]


def _collect_permissions(apps, model_perm_list):
    Permission = apps.get_model('auth', 'Permission')
    perms = []
    for model_name, suffixes in model_perm_list:
        for suffix in suffixes:
            codename = f'{suffix}_{model_name}'
            try:
                perm = Permission.objects.get(codename=codename, content_type__app_label=APP_LABEL)
                perms.append(perm)
            except Permission.DoesNotExist:
                pass
    return perms


def assign_group_permissions(apps, schema_editor):
    Group = apps.get_model('auth', 'Group')
    wi_user_group, _ = Group.objects.get_or_create(name='Warehouse Inspection User')
    wi_admin_group, _ = Group.objects.get_or_create(name='Warehouse Inspection Admin')
    wi_user_group.permissions.set(_collect_permissions(apps, USER_MODEL_PERMS))
    wi_admin_group.permissions.set(_collect_permissions(apps, ADMIN_MODEL_PERMS))


def remove_group_permissions(apps, schema_editor):
    Group = apps.get_model('auth', 'Group')
    for group_name in ('Warehouse Inspection User', 'Warehouse Inspection Admin'):
        try:
            Group.objects.get(name=group_name).permissions.clear()
        except Group.DoesNotExist:
            pass


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('auth', '0012_alter_user_first_name_max_length'),
    ]

    operations = [
        migrations.CreateModel(
            name='WarehouseInspectionBuilding',
            fields=[
                ('building_id', models.AutoField(primary_key=True, serialize=False)),
                ('building_name', models.CharField(max_length=150, unique=True)),
                ('building_order', models.PositiveIntegerField(default=0)),
                ('is_active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'ordering': ['building_order', 'building_name'],
                'indexes': [
                    models.Index(fields=['is_active', 'building_order'], name='warehouse_i_buildi_idx'),
                ],
            },
        ),
        migrations.CreateModel(
            name='ConditionCategory',
            fields=[
                ('condition_category_id', models.AutoField(primary_key=True, serialize=False)),
                ('condition_category_name', models.CharField(max_length=255)),
                ('description', models.TextField(blank=True, null=True)),
                ('entity_type', models.CharField(choices=[('admin', 'Admin'), ('user', 'User')], default='admin', max_length=20)),
                ('created_by', models.EmailField(max_length=254)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('deleted_by', models.EmailField(blank=True, max_length=254, null=True)),
                ('deleted_at', models.DateTimeField(blank=True, null=True)),
                ('is_deleted', models.BooleanField(default=False)),
                ('building', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='conditions', to='warehouse_inspection.warehouseinspectionbuilding')),
            ],
            options={
                'ordering': ['building__building_order', '-created_at'],
                'unique_together': {('building', 'condition_category_name')},
                'indexes': [
                    models.Index(fields=['entity_type', 'is_deleted'], name='warehouse_i_entity__idx'),
                    models.Index(fields=['created_by'], name='warehouse_i_created__idx'),
                    models.Index(fields=['building', 'is_deleted'], name='warehouse_i_build_c_idx'),
                ],
            },
        ),
        migrations.CreateModel(
            name='WarehouseInspectionFloor',
            fields=[
                ('floor_id', models.AutoField(primary_key=True, serialize=False)),
                ('floor_name', models.CharField(max_length=100)),
                ('floor_order', models.PositiveIntegerField(default=0)),
                ('is_active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('building', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='floors', to='warehouse_inspection.warehouseinspectionbuilding')),
            ],
            options={
                'ordering': ['building__building_order', 'floor_order', 'floor_name'],
                'unique_together': {('building', 'floor_name')},
                'indexes': [
                    models.Index(fields=['is_active', 'floor_order'], name='warehouse_i_is_acti_idx'),
                    models.Index(fields=['building', 'is_active'], name='warehouse_i_build_f_idx'),
                ],
            },
        ),
        migrations.CreateModel(
            name='WarehouseInspectionCheckpoint',
            fields=[
                ('checkpoint_id', models.AutoField(primary_key=True, serialize=False)),
                ('checkpoint_name', models.CharField(max_length=500)),
                ('checkpoint_description', models.TextField(blank=True, null=True)),
                ('checkpoint_order', models.IntegerField(default=0)),
                ('is_active', models.BooleanField(default=True)),
                ('created_by', models.EmailField(max_length=254)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('internal_department_email', models.EmailField(blank=True, help_text='Department email to keep in CC when this checkpoint is submitted.', max_length=254, null=True)),
                ('condition_category', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='checkpoints', to='warehouse_inspection.conditioncategory')),
            ],
            options={
                'ordering': ['condition_category', 'checkpoint_order'],
                'unique_together': {('condition_category', 'checkpoint_name')},
                'indexes': [
                    models.Index(fields=['condition_category', 'checkpoint_order'], name='warehouse_i_condition_idx'),
                ],
            },
        ),
        migrations.CreateModel(
            name='WarehouseInspectionFloorAssignment',
            fields=[
                ('assignment_id', models.AutoField(primary_key=True, serialize=False)),
                ('is_applicable', models.BooleanField(default=True)),
                ('responsible_email', models.EmailField(blank=True, max_length=254, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('checkpoint', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='floor_assignments', to='warehouse_inspection.warehouseinspectioncheckpoint')),
                ('floor', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='checkpoint_assignments', to='warehouse_inspection.warehouseinspectionfloor')),
            ],
            options={
                'ordering': ['checkpoint__condition_category', 'checkpoint__checkpoint_order', 'floor__floor_order'],
                'unique_together': {('checkpoint', 'floor')},
                'indexes': [
                    models.Index(fields=['floor', 'is_applicable'], name='warehouse_i_floor_i_idx'),
                    models.Index(fields=['responsible_email'], name='warehouse_i_respons_idx'),
                ],
            },
        ),
        migrations.CreateModel(
            name='WarehouseInspectionSubmission',
            fields=[
                ('submission_id', models.AutoField(primary_key=True, serialize=False)),
                ('submitted_by_email', models.EmailField(max_length=254)),
                ('submitted_by_name', models.CharField(blank=True, max_length=255)),
                ('notes', models.TextField(blank=True, null=True)),
                ('submitted_at', models.DateTimeField(auto_now_add=True)),
                ('email_to', models.JSONField(blank=True, default=list)),
                ('email_cc', models.JSONField(blank=True, default=list)),
                ('email_sent', models.BooleanField(default=False)),
                ('email_sent_at', models.DateTimeField(blank=True, null=True)),
                ('email_error', models.TextField(blank=True, null=True)),
                ('building', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='inspection_submissions', to='warehouse_inspection.warehouseinspectionbuilding')),
                ('condition_category', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='inspection_submissions', to='warehouse_inspection.conditioncategory')),
                ('floor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='inspection_submissions', to='warehouse_inspection.warehouseinspectionfloor')),
            ],
            options={
                'ordering': ['-submitted_at'],
                'indexes': [
                    models.Index(fields=['submitted_by_email', 'submitted_at'], name='warehouse_i_submitt_idx'),
                    models.Index(fields=['condition_category', 'floor'], name='warehouse_i_conditi_idx'),
                    models.Index(fields=['email_sent'], name='warehouse_i_email_s_idx'),
                    models.Index(fields=['building', 'submitted_at'], name='warehouse_i_build_s_idx'),
                ],
            },
        ),
        migrations.CreateModel(
            name='WarehouseInspectionResponse',
            fields=[
                ('response_id', models.AutoField(primary_key=True, serialize=False)),
                ('response', models.CharField(choices=[('yes', 'Yes'), ('no', 'No')], max_length=20)),
                ('comments', models.TextField(blank=True, null=True)),
                ('responded_by_email', models.EmailField(max_length=254)),
                ('responded_at', models.DateTimeField(auto_now_add=True)),
                ('warehouse_floor', models.CharField(blank=True, max_length=50, null=True)),
                ('internal_department_email', models.EmailField(blank=True, max_length=254, null=True)),
                ('responsible_email', models.EmailField(blank=True, max_length=254, null=True)),
                ('checkpoint', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='warehouse_inspection.warehouseinspectioncheckpoint')),
                ('floor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='warehouse_inspection.warehouseinspectionfloor')),
                ('floor_assignment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='warehouse_inspection.warehouseinspectionfloorassignment')),
                ('submission', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='responses', to='warehouse_inspection.warehouseinspectionsubmission')),
            ],
            options={
                'ordering': ['-responded_at'],
                'indexes': [
                    models.Index(fields=['responded_by_email', 'responded_at'], name='warehouse_i_responded__idx'),
                    models.Index(fields=['submission', 'checkpoint'], name='warehouse_i_submiss_idx'),
                    models.Index(fields=['floor', 'response'], name='warehouse_i_floor_r_idx'),
                ],
            },
        ),
        migrations.CreateModel(
            name='WarehouseInspectionSecondSubmission',
            fields=[
                ('second_submission_id', models.AutoField(primary_key=True, serialize=False)),
                ('submitted_by_email', models.EmailField(max_length=254)),
                ('submitted_by_name', models.CharField(blank=True, max_length=255)),
                ('notes', models.TextField(blank=True, null=True)),
                ('inspection_date', models.DateField(default=django.utils.timezone.localdate)),
                ('submitted_at', models.DateTimeField(auto_now_add=True)),
                ('email_to', models.JSONField(blank=True, default=list)),
                ('email_cc', models.JSONField(blank=True, default=list)),
                ('email_sent', models.BooleanField(default=False)),
                ('email_sent_at', models.DateTimeField(blank=True, null=True)),
                ('email_error', models.TextField(blank=True, null=True)),
                ('building', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='second_inspection_submissions', to='warehouse_inspection.warehouseinspectionbuilding')),
                ('condition_category', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='second_inspection_submissions', to='warehouse_inspection.conditioncategory')),
                ('first_submission', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='second_inspections', to='warehouse_inspection.warehouseinspectionsubmission')),
                ('floor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='second_inspection_submissions', to='warehouse_inspection.warehouseinspectionfloor')),
            ],
            options={
                'ordering': ['-submitted_at'],
                'indexes': [
                    models.Index(fields=['submitted_by_email', 'inspection_date'], name='wh_second_submit_idx'),
                    models.Index(fields=['building', 'inspection_date'], name='wh_second_build_idx'),
                    models.Index(fields=['condition_category', 'floor'], name='wh_second_scope_idx'),
                    models.Index(fields=['email_sent'], name='wh_second_email_idx'),
                ],
                'constraints': [
                    models.UniqueConstraint(
                        fields=['building', 'condition_category', 'floor', 'submitted_by_email', 'inspection_date'],
                        name='wh_second_daily_unique',
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name='WarehouseInspectionSecondResponse',
            fields=[
                ('second_response_id', models.AutoField(primary_key=True, serialize=False)),
                ('response', models.CharField(choices=[('yes', 'Yes'), ('no', 'No')], max_length=20)),
                ('comments', models.TextField(blank=True, null=True)),
                ('responsible_email', models.EmailField(blank=True, max_length=254, null=True)),
                ('internal_department_email', models.EmailField(blank=True, max_length=254, null=True)),
                ('responded_by_email', models.EmailField(max_length=254)),
                ('responded_at', models.DateTimeField(auto_now_add=True)),
                ('warehouse_floor', models.CharField(blank=True, max_length=50, null=True)),
                ('checkpoint', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='warehouse_inspection.warehouseinspectioncheckpoint')),
                ('floor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='warehouse_inspection.warehouseinspectionfloor')),
                ('floor_assignment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='warehouse_inspection.warehouseinspectionfloorassignment')),
                ('submission', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='responses', to='warehouse_inspection.warehouseinspectionsecondsubmission')),
            ],
            options={
                'ordering': ['-responded_at'],
                'indexes': [
                    models.Index(fields=['responded_by_email', 'responded_at'], name='wh_second_resp_user_idx'),
                    models.Index(fields=['submission', 'checkpoint'], name='wh_second_resp_sub_idx'),
                    models.Index(fields=['floor', 'response'], name='wh_second_resp_floor_idx'),
                ],
                'constraints': [
                    models.UniqueConstraint(fields=['submission', 'checkpoint'], name='wh_second_resp_once'),
                ],
            },
        ),
        migrations.RunPython(backfill_default_building, migrations.RunPython.noop),
        migrations.RunPython(create_warehouse_inspection_role_groups, migrations.RunPython.noop),
        migrations.RunPython(assign_group_permissions, remove_group_permissions),
    ]
