from django.db import migrations, models


class Migration(migrations.Migration):
    """活动成员行的部分唯一约束，独立于 0009 的数据回填/去重（见 0009 注释：PG 拒绝同事务建索引）。"""

    dependencies = [
        ('organizations', '0009_organizationmember_role'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='organizationmember',
            constraint=models.UniqueConstraint(
                fields=('user', 'organization'),
                condition=models.Q(deleted_at__isnull=True),
                name='uniq_active_organization_member',
            ),
        ),
    ]
