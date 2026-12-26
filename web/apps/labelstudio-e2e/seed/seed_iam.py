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

    print('seeded:', {name: users[name].email for name in users}, flush=True)


if __name__ == '__main__':
    seed()
