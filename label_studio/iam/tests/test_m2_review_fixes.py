"""M2/M3 终审修复的回归测试（评审 Critical #1-#4 + Important #5/#6/#9/#10）。"""

import json

from django.urls import reverse
from iam.models import IamIdentityProvider
from iam.roles import Role
from organizations.models import OrganizationMember
from organizations.tests.factories import OrganizationFactory
from projects.tests.factories import ProjectFactory
from rest_framework.test import APITestCase
from users.tests.factories import UserFactory

TOKEN = 'scim-tok-fixes'


class ScimPatchOpCaseInsensitiveTests(APITestCase):
    """Critical #1/#2：RFC 7644 op 大小写不敏感；Entra 发送 Replace/Add/Remove。"""

    def setUp(self):
        self.org = OrganizationFactory()
        IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c', scim_token=TOKEN
        )
        from iam.tests.utils import set_member

        self.target = UserFactory(email='case@example.com')
        set_member(self.target, self.org, role=Role.ANNOTATOR)

    def _patch(self, path, body):
        return self.client.patch(
            path,
            data=json.dumps(body),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )

    def test_capitalized_replace_deactivates(self):
        url = reverse('iam:scim-user-detail', kwargs={'user_id': self.target.pk})
        response = self._patch(url, {'Operations': [{'op': 'Replace', 'path': 'active', 'value': False}]})
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.assertFalse(json.loads(response.content)['active'])
        member = OrganizationMember.objects.get(user=self.target, organization=self.org)
        self.assertIsNotNone(member.deleted_at)

    def test_lower_replace_path_form_still_works(self):
        url = reverse('iam:scim-user-detail', kwargs={'user_id': self.target.pk})
        response = self._patch(url, {'Operations': [{'op': 'replace', 'value': {'active': False}}]})
        self.assertEqual(response.status_code, 200)


class ScimGroupsOpCaseTests(APITestCase):
    """Critical #2：Groups 的 Add/Remove 大小写不敏感。"""

    def setUp(self):
        self.org = OrganizationFactory()
        self.idp = IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c', scim_token=TOKEN
        )
        self.project = ProjectFactory(organization=self.org)
        from iam.models import IamScimGroupMapping
        from iam.tests.utils import set_member

        IamScimGroupMapping.objects.create(idp=self.idp, scim_group_display='team-a', project=self.project)
        self.member = UserFactory(email='grp@example.com')
        set_member(self.member, self.org, role=Role.ANNOTATOR)

    def test_capitalized_add_enables_membership(self):
        from projects.models import ProjectMember

        url = reverse('iam:scim-groups')
        response = self.client.patch(
            url,
            data=json.dumps(
                {
                    'displayName': 'team-a',
                    'Operations': [{'op': 'Add', 'path': 'members', 'value': [{'value': self.member.pk}]}],
                }
            ),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(response.status_code, 204, response.content[:200])
        self.assertTrue(ProjectMember.objects.filter(project=self.project, user=self.member, enabled=True).exists())

    def test_capitalized_remove_disables_membership(self):
        from projects.models import ProjectMember

        ProjectMember.objects.create(project=self.project, user=self.member, enabled=True)
        url = reverse('iam:scim-groups')
        response = self.client.patch(
            url,
            data=json.dumps(
                {
                    'displayName': 'team-a',
                    'Operations': [{'op': 'Remove', 'path': 'members', 'value': [{'value': self.member.pk}]}],
                }
            ),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(response.status_code, 204)
        self.assertFalse(ProjectMember.objects.get(project=self.project, user=self.member).enabled)


class ScimLastAdminPostTests(APITestCase):
    """Critical #3：POST /Users 触发最后管理员保护 → 400 SCIM error 而非 500。"""

    def setUp(self):
        self.org = OrganizationFactory()
        IamIdentityProvider.objects.create(
            organization=self.org,
            discovery_url='https://x.example.com/w',
            client_id='c',
            scim_token=TOKEN,
            default_role=Role.ANNOTATOR,
        )

    def test_post_sole_admin_keeps_admin_role_and_succeeds(self):
        """角色保留后，重复供给不降级唯一管理员——保护因无降级而不再触发（自洽语义）。

        显式降级路径（PATCH/DELETE）仍受保护（ScimUserLifecycleTests 已覆盖）。
        """
        url = reverse('iam:scim-users')
        response = self.client.post(
            url,
            data=json.dumps({'userName': self.org.created_by.email}),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        member = OrganizationMember.objects.get(user=self.org.created_by, organization=self.org)
        self.assertEqual(member.role, Role.ADMIN)

    def test_post_multi_admin_reprovision_keeps_admin_role(self):
        """Important #6：重复 POST 不降级既有管理员角色（双 admin 场景）。"""
        second = UserFactory(email='second@example.com', active_organization=self.org)
        from iam.tests.utils import set_member

        set_member(second, self.org, role=Role.ADMIN)
        url = reverse('iam:scim-users')
        self.client.post(
            url,
            data=json.dumps({'userName': self.org.created_by.email}),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        second_call = self.client.post(
            url,
            data=json.dumps({'userName': self.org.created_by.email}),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(second_call.status_code, 200, second_call.content[:300])
        member = OrganizationMember.objects.get(user=self.org.created_by, organization=self.org)
        self.assertEqual(member.role, Role.ADMIN)


class GroupMappingCrossOrgTests(APITestCase):
    """Critical #4：组映射的 project 必须属于目标组织。"""

    def setUp(self):
        self.org = OrganizationFactory()
        self.other_org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c'
        )
        self.client.force_authenticate(user=self.admin)

    def test_cannot_map_other_org_project(self):
        other_project = ProjectFactory(organization=self.other_org)
        url = reverse('iam:idp-group-mappings', kwargs={'pk': self.org.pk})
        response = self.client.post(
            url,
            {'scim_group_display': 'evil', 'project': other_project.pk},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.content[:300])


class IdpPutPreservesUnmanagedFieldsTests(APITestCase):
    """Important #5：PUT 不重置 UI 未发送的 scopes/use_pkce。"""

    def setUp(self):
        self.org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        self.idp = IamIdentityProvider.objects.create(
            organization=self.org,
            discovery_url='https://x.example.com/w',
            client_id='c',
            scopes='openid profile email groups',
            use_pkce=False,
        )
        self.client.force_authenticate(user=self.admin)

    def test_put_keeps_scopes_and_pkce_when_omitted(self):
        url = reverse('iam:idp-detail', kwargs={'pk': self.org.pk})
        response = self.client.put(
            url,
            {'discovery_url': 'https://y.example.com/w', 'client_id': 'c2', 'default_role': Role.ANNOTATOR},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.idp.refresh_from_db()
        self.assertEqual(self.idp.scopes, 'openid profile email groups')
        self.assertFalse(self.idp.use_pkce)


class ScimDeactivateUsesCanonicalSoftDeleteTests(APITestCase):
    """Important #9：停用走 canonical soft_delete（task_lock 清理 + active_organization 重指）。"""

    def setUp(self):
        self.org = OrganizationFactory()
        IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c', scim_token=TOKEN
        )
        from iam.tests.utils import set_member

        self.target = UserFactory(email='leaver@example.com', active_organization=self.org)
        set_member(self.target, self.org, role=Role.ANNOTATOR)

    def test_deactivate_reassigns_active_org(self):
        url = reverse('iam:scim-user-detail', kwargs={'user_id': self.target.pk})
        response = self.client.delete(url, HTTP_AUTHORIZATION=f'Bearer {TOKEN}')
        self.assertEqual(response.status_code, 204, response.content[:200])
        self.target.refresh_from_db()
        # 失去唯一组织后 active_organization 应被 soft_delete 重指（无其它组织 → None）
        self.assertIsNone(self.target.active_organization_id)
