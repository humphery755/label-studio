"""IAM e2e 种子数据：幂等地创建组织与四类用户（admin / annotator / pending / outsider）。

用法（在仓库根）：
    DJANGO_DB=sqlite DEBUG=true uv run python web/apps/labelstudio-e2e/seed/seed_iam.py
"""

import os
import sys

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))
sys.path.insert(0, _REPO_ROOT)
sys.path.insert(0, os.path.join(_REPO_ROOT, 'label_studio'))

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings.label_studio')

import django  # noqa: E402

django.setup()

from organizations.models import Organization, OrganizationMember  # noqa: E402
from users.models import User  # noqa: E402

from iam.provisioning import set_membership  # noqa: E402
from iam.roles import Role  # noqa: E402

PASSWORD = 'iam-e2e-password-2026'
USERS = {
    'admin': 'iam-e2e-admin@example.com',
    'annotator': 'iam-e2e-annotator@example.com',
    'pending': 'iam-e2e-pending@example.com',
    'outsider': 'iam-e2e-outsider@example.com',
}


def seed() -> None:
    org, _ = Organization.objects.get_or_create(title='iam-e2e-org')

    def make_user(email: str) -> User:
        user, created = User.objects.get_or_create(email=email, defaults={'username': email})
        if created:
            user.set_password(PASSWORD)
            user.save()
        return user

    users = {name: make_user(email) for name, email in USERS.items()}

    for name in ('admin', 'annotator', 'pending'):
        user = users[name]
        user.active_organization = org
        user.save(update_fields=['active_organization'])
        approved = name != 'pending'
        set_membership(user, org, role=Role.ADMIN if name == 'admin' else Role.ANNOTATOR, approved=approved)

    # 清理本种子组织的其它测试残留行，保证约束与断言前提成立
    OrganizationMember.objects.filter(organization=org, deleted_at__isnull=True).exclude(
        user__email__in=[USERS[n] for n in ('admin', 'annotator', 'pending')]
    ).delete()

    # e2e 断言登录页 SSO 链接可见性用的 IdP 配置（端点为占位，不实际登录）
    from iam.models import IamIdentityProvider

    IamIdentityProvider.objects.get_or_create(
        organization=org,
        defaults={
            'discovery_url': 'https://idp.e2e.invalid/.well-known/openid-configuration',
            'client_id': 'ls-e2e',
        },
    )

    # 部门树 + 继承挂载（U14）：交付部/一科/二科；annotator ∈ 交付部；项目挂一科
    from iam.models import IamUnitMember, IamUnitProjectLink
    from iam.units import create_unit
    from projects.models import Project
    from tasks.models import Task

    root = _get_or_create_unit(org, '交付部')
    one = _get_or_create_unit(org, '一科', parent=root)
    _get_or_create_unit(org, '二科', parent=root)
    project, _ = Project.objects.get_or_create(
        title='uma-e2e',
        organization=org,
        defaults={
            'created_by': users['admin'],
            'label_config': (
                '<View><Text name="text" value="$text"/>'
                '<Choices name="choice" toName="text"><Choice value="a"/></Choices></View>'
            ),
        },
    )
    IamUnitProjectLink.objects.get_or_create(unit=one, project=project)
    IamUnitMember.objects.get_or_create(unit=root, user=users['annotator'], defaults={'source': 'manual'})
    Task.objects.get_or_create(project=project, data={'text': 'org-units-e2e'})

    print('seeded:', {name: users[name].email for name in users}, flush=True)
    print('org-units seed:', {'project': project.pk, 'unit_one': one.pk}, flush=True)


def _get_or_create_unit(org, name, parent=None):
    """幂等建部门：按 (org, path) 查，没有才 create_unit。"""
    from iam.models import IamOrgUnit
    from iam.units import create_unit

    path = f'{parent.path}/{name}' if parent else f'/{name}'
    unit = IamOrgUnit.objects.filter(organization=org, path=path).first()
    if unit is None:
        unit = create_unit(org, name, parent=parent)
    return unit


if __name__ == '__main__':
    seed()
