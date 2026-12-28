"""审计落点全覆盖 + audit/explain API（Spec §5.6/§8）。"""

import json

from django.urls import reverse
from iam.audit import record
from iam.models import IamAuditEvent, IamUnitMember, IamUnitProjectLink
from iam.tests.utils import set_member
from iam.units import create_unit
from organizations.tests.factories import OrganizationFactory
from projects.models import ProjectMember
from projects.tests.factories import ProjectFactory
from rest_framework.test import APITestCase
from users.tests.factories import UserFactory

TOKEN = 'scim-tok-audit'


class ScimAuditLandingTests(APITestCase):
    """SCIM Users/Groups 的审计落点。"""

    def setUp(self) -> None:
        from iam.models import IamIdentityProvider

        self.org = OrganizationFactory()
        self.idp = IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c', scim_token=TOKEN
        )
        self.unit = create_unit(self.org, '交付部')

    def test_scim_user_provision_audited(self) -> None:
        response = self.client.post(
            reverse('iam:scim-users'),
            data=json.dumps({'userName': 'prov@example.com', 'externalId': 'ex-1'}),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(response.status_code, 201, response.content[:200])
        row = IamAuditEvent.objects.get(organization=self.org, event='scim_user_provision')
        self.assertEqual(row.source, 'scim')
        self.assertEqual(row.user.email, 'prov@example.com')

    def test_group_member_add_remove_audited(self) -> None:
        from iam.models import IamScimGroupMapping

        IamScimGroupMapping.objects.create(idp=self.idp, scim_group_display='dept', unit=self.unit, external_id='g1')
        member = UserFactory(email='grp@example.com', active_organization=self.org)
        set_member(member, self.org, role='annotator')
        add = self.client.patch(
            reverse('iam:scim-group-detail', kwargs={'display': 'dept'}),
            data=json.dumps(
                {
                    'displayName': 'dept',
                    'Operations': [{'op': 'add', 'path': 'members', 'value': [{'value': member.pk}]}],
                }
            ),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(add.status_code, 204, add.content[:300])
        row = IamAuditEvent.objects.get(organization=self.org, event='scim_group_member_add')
        self.assertIn('dept', row.rule)
        self.assertIn('unit', row.rule)

        remove = self.client.patch(
            reverse('iam:scim-group-detail', kwargs={'display': 'dept'}),
            data=json.dumps(
                {
                    'displayName': 'dept',
                    'Operations': [{'op': 'remove', 'path': 'members', 'value': [{'value': member.pk}]}],
                }
            ),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(remove.status_code, 204)
        self.assertTrue(IamAuditEvent.objects.filter(organization=self.org, event='scim_group_member_remove').exists())

    def test_group_rename_audited(self) -> None:
        self.client.post(
            reverse('iam:scim-groups'),
            data=json.dumps({'displayName': 'old-name', 'externalId': 'rx1'}),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        renamed = self.client.post(
            reverse('iam:scim-groups'),
            data=json.dumps({'displayName': 'new-name', 'externalId': 'rx1'}),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(renamed.status_code, 200, renamed.content[:200])
        row = IamAuditEvent.objects.get(organization=self.org, event='scim_group_rename')
        self.assertEqual(row.detail.get('old'), 'old-name')
        self.assertEqual(row.detail.get('new'), 'new-name')


class OidcLoginAuditTests(APITestCase):
    def test_login_provision_audited(self) -> None:
        from iam.models import IamClaimRoleMapping, IamIdentityProvider
        from iam.oidc_provisioning import provision_oidc_user

        org = OrganizationFactory()
        idp = IamIdentityProvider.objects.create(
            organization=org, discovery_url='https://x.example.com/w', client_id='c'
        )
        unit = create_unit(org, '交付部')
        IamClaimRoleMapping.objects.create(idp=idp, claim_name='groups', claim_value='dept-a', role='admin', unit=unit)
        provision_oidc_user({'email': 'login@example.com', 'groups': ['dept-a']}, idp)
        row = IamAuditEvent.objects.get(organization=org, event='login_provision')
        self.assertEqual(row.source, 'oidc')
        self.assertEqual(row.user.email, 'login@example.com')
        self.assertEqual(row.detail.get('role'), 'admin')
        self.assertEqual(row.detail.get('joined_units'), ['/交付部'])
        self.assertEqual(row.detail.get('removed_units'), [])


class ManualAuditLandingTests(APITestCase):
    """管理 API 的 manual 审计落点。"""

    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        set_member(self.admin, self.org, role='admin')
        self.client.force_authenticate(self.admin)

    def test_unit_crud_audited(self) -> None:
        created = self.client.post(reverse('iam:org-units', kwargs={'pk': self.org.pk}), {'name': '交付部'})
        self.assertEqual(created.status_code, 201)
        self.assertTrue(
            IamAuditEvent.objects.filter(organization=self.org, event='unit_create', source='manual').exists()
        )
        unit_id = created.json()['id']
        self.client.patch(
            reverse('iam:org-unit-detail', kwargs={'pk': self.org.pk, 'unit_id': unit_id}), {'name': '交付二部'}
        )
        self.assertTrue(IamAuditEvent.objects.filter(organization=self.org, event='unit_rename').exists())
        self.client.delete(reverse('iam:org-unit-detail', kwargs={'pk': self.org.pk, 'unit_id': unit_id}))
        self.assertTrue(IamAuditEvent.objects.filter(organization=self.org, event='unit_delete').exists())

    def test_member_and_link_audited(self) -> None:
        unit = create_unit(self.org, '交付部')
        project = ProjectFactory(organization=self.org)
        user = UserFactory(active_organization=self.org)
        set_member(user, self.org, role='annotator')

        linked = self.client.post(
            reverse('iam:unit-projects', kwargs={'pk': self.org.pk, 'unit_id': unit.pk}), {'project': project.pk}
        )
        self.assertEqual(linked.status_code, 201)
        added = self.client.post(
            reverse('iam:unit-members', kwargs={'pk': self.org.pk, 'unit_id': unit.pk}), {'user_id': user.pk}
        )
        self.assertEqual(added.status_code, 201)
        self.assertTrue(IamAuditEvent.objects.filter(organization=self.org, event='unit_project_link').exists())
        self.assertTrue(IamAuditEvent.objects.filter(organization=self.org, event='unit_member_add').exists())

        self.client.delete(
            reverse('iam:unit-member-detail', kwargs={'pk': self.org.pk, 'unit_id': unit.pk, 'user_id': user.pk})
        )
        self.client.delete(
            reverse(
                'iam:unit-project-detail', kwargs={'pk': self.org.pk, 'unit_id': unit.pk, 'project_id': project.pk}
            )
        )
        self.assertTrue(IamAuditEvent.objects.filter(organization=self.org, event='unit_member_remove').exists())
        self.assertTrue(IamAuditEvent.objects.filter(organization=self.org, event='unit_project_unlink').exists())


class AuditApiTests(APITestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        set_member(self.admin, self.org, role='admin')
        self.user = UserFactory(active_organization=self.org)
        set_member(self.user, self.org, role='annotator')

    def _url(self, query=None):
        url = reverse('iam:org-audit', kwargs={'pk': self.org.pk})
        return f'{url}?{query}' if query else url

    def test_list_filters_and_pagination(self) -> None:
        for _ in range(3):
            record(self.org.pk, 'unit_create', source='scim', user_id=self.user.pk)
        record(self.org.pk, 'unit_create', source='manual', user_id=self.admin.pk)
        self.client.force_authenticate(self.admin)

        all_rows = self.client.get(self._url()).json()
        self.assertEqual(all_rows['total'], 4)
        self.assertEqual(len(all_rows['results']), 4)

        by_source = self.client.get(self._url('source=scim')).json()
        self.assertEqual(by_source['total'], 3)

        by_user = self.client.get(self._url(f'user={self.admin.pk}')).json()
        self.assertEqual(by_user['total'], 1)

        limited = self.client.get(self._url('limit=2&offset=0')).json()
        self.assertEqual(len(limited['results']), 2)
        self.assertEqual(limited['results'][0]['email'], self.admin.email)

    def test_non_admin_forbidden(self) -> None:
        self.client.force_authenticate(self.user)
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 403)


class AccessExplainApiTests(APITestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        set_member(self.admin, self.org, role='admin')
        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role='annotator')
        self.root = create_unit(self.org, '交付部')
        self.one = create_unit(self.org, '一科', parent=self.root)
        self.project = ProjectFactory(organization=self.org)
        IamUnitProjectLink.objects.create(unit=self.one, project=self.project)
        self.direct_project = ProjectFactory(organization=self.org)
        ProjectMember.objects.create(project=self.direct_project, user=self.annotator, enabled=True)

    def _url(self, query):
        return f'{reverse("iam:org-access-explain", kwargs={"pk": self.org.pk})}?{query}'

    def test_forward_user_explain(self) -> None:
        """正向：annotator ∈ 交付部 → 一科挂载项目为继承（inherited=True），直接项目 direct=True。"""
        IamUnitMember.objects.create(unit=self.root, user=self.annotator, source='manual')
        self.client.force_authenticate(self.admin)
        body = self.client.get(self._url(f'user={self.annotator.pk}')).json()
        self.assertFalse(body['is_admin'])
        by_project = {row['project']: row for row in body['projects']}
        inherited = by_project[self.project.pk]
        self.assertFalse(inherited['direct'])
        self.assertEqual(
            inherited['units'],
            [{'member_path': '/交付部', 'linked_path': '/交付部/一科', 'inherited': True, 'source': 'manual'}],
        )
        direct = by_project[self.direct_project.pk]
        self.assertTrue(direct['direct'])
        self.assertEqual(direct['units'], [])

    def test_own_unit_not_inherited(self) -> None:
        IamUnitMember.objects.create(unit=self.one, user=self.annotator, source='scim')
        self.client.force_authenticate(self.admin)
        body = self.client.get(self._url(f'user={self.annotator.pk}')).json()
        by_project = {row['project']: row for row in body['projects']}
        own = by_project[self.project.pk]['units'][0]
        self.assertFalse(own['inherited'])
        self.assertEqual(own['member_path'], '/交付部/一科')

    def test_admin_explain_full_org(self) -> None:
        self.client.force_authenticate(self.admin)
        body = self.client.get(self._url(f'user={self.admin.pk}')).json()
        self.assertTrue(body['is_admin'])
        self.assertEqual(len(body['projects']), 2)

    def test_reverse_project_explain(self) -> None:
        IamUnitMember.objects.create(unit=self.root, user=self.annotator, source='manual')
        self.client.force_authenticate(self.admin)
        body = self.client.get(self._url(f'project={self.project.pk}')).json()
        users = {row['user']: row for row in body['users']}
        self.assertTrue(users[self.admin.pk]['admin'])
        row = users[self.annotator.pk]
        self.assertFalse(row['admin'])
        self.assertFalse(row['direct'])
        self.assertEqual(row['units'][0]['member_path'], '/交付部')

    def test_forward_explain_excludes_deactivated_member(self) -> None:
        """停用成员不得出现在来源分解——explain 必须与 enforcement 同语义（评审 I1）。"""
        from organizations.models import OrganizationMember

        IamUnitMember.objects.create(unit=self.root, user=self.annotator, source='manual')
        OrganizationMember.objects.get(user=self.annotator, organization=self.org).soft_delete()
        self.client.force_authenticate(self.admin)
        body = self.client.get(self._url(f'user={self.annotator.pk}')).json()
        self.assertEqual(body['projects'], [])

    def test_reverse_explain_excludes_deactivated_member(self) -> None:
        from organizations.models import OrganizationMember
        from projects.models import ProjectMember

        IamUnitMember.objects.create(unit=self.root, user=self.annotator, source='manual')
        ProjectMember.objects.create(project=self.direct_project, user=self.annotator, enabled=True)
        OrganizationMember.objects.get(user=self.annotator, organization=self.org).soft_delete()
        self.client.force_authenticate(self.admin)
        body = self.client.get(self._url(f'project={self.project.pk}')).json()
        self.assertNotIn(self.annotator.pk, {row['user'] for row in body['users']})
        direct_body = self.client.get(self._url(f'project={self.direct_project.pk}')).json()
        self.assertNotIn(self.annotator.pk, {row['user'] for row in direct_body['users']})

    def test_non_admin_forbidden(self) -> None:
        self.client.force_authenticate(self.annotator)
        response = self.client.get(self._url(f'user={self.annotator.pk}'))
        self.assertEqual(response.status_code, 403)
