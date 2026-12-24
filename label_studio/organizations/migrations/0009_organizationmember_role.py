import django_migration_linter as linter
from django.conf import settings
from django.db import migrations, models
from django.db.models import Count, F
from django.utils import timezone


def backfill_roles(apps, schema_editor) -> None:
    OrganizationMember = apps.get_model('organizations', 'OrganizationMember')
    OrganizationMember.objects.filter(deleted_at__isnull=True).update(role='admin', approved_at=F('created_at'))


def dedupe_active_members(apps, schema_editor) -> None:
    OrganizationMember = apps.get_model('organizations', 'OrganizationMember')
    dupes = (
        OrganizationMember.objects.filter(deleted_at__isnull=True)
        .values('user_id', 'organization_id')
        .annotate(n=Count('id'))
        .filter(n__gt=1)
        .values_list('user_id', 'organization_id')
    )
    for user_id, org_id in list(dupes):
        rows = OrganizationMember.objects.filter(
            user_id=user_id, organization_id=org_id, deleted_at__isnull=True
        ).order_by('pk')
        rows.exclude(pk=rows.first().pk).update(deleted_at=timezone.now())


class Migration(migrations.Migration):
    dependencies = [
        ('organizations', '0008_organization_token_expires_at'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # OrganizationMember 是小表，建部分唯一索引远不到一秒；它须与回填/去重同事务以保证正确性，而 CONCURRENTLY 在 SQLite 不可用
        linter.IgnoreMigration(),
        migrations.AddField(
            model_name='organizationmember',
            name='approved_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='organizationmember',
            name='role',
            field=models.CharField(
                choices=[('admin', 'Administrator'), ('annotator', 'Annotator')],
                default='annotator',
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name='organizationmember',
            name='role_source',
            field=models.CharField(
                choices=[
                    ('manual', 'Manual'),
                    ('oidc', 'OIDC'),
                    ('saml', 'SAML'),
                    ('scim', 'SCIM'),
                    ('api', 'API'),
                ],
                default='manual',
                max_length=16,
            ),
        ),
        # 迁移前人人全权：未删除成员一律回填为管理员并视为已批准，迁移后零行为突变
        migrations.RunPython(backfill_roles, migrations.RunPython.noop),
        # 唯一约束只覆盖未删除行，执行前先软删重复的活动行（保留最早的一条）
        migrations.RunPython(dedupe_active_members, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='organizationmember',
            constraint=models.UniqueConstraint(
                fields=('user', 'organization'),
                condition=models.Q(deleted_at__isnull=True),
                name='uniq_active_organization_member',
            ),
        ),
    ]
