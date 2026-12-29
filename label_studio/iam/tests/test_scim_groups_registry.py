"""SCIM 组资源注册表：稳定键寻址与改名跟随（Spec §7.1）。"""

import json

from django.urls import reverse
from iam.models import IamScimGroupMapping
from iam.tests.utils import set_member
from iam.units import create_unit
from organizations.tests.factories import OrganizationFactory
from projects.tests.factories import ProjectFactory
from rest_framework.test import APITestCase
from users.tests.factories import UserFactory

TOKEN = 'scim-tok-registry'


class ScimGroupRegistryTests(APITestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.idp = self._idp(self.org)
        self.project = ProjectFactory(organization=self.org)

    @staticmethod
    def _idp(org):
        from iam.models import IamIdentityProvider

        return IamIdentityProvider.objects.create(
            organization=org, discovery_url='https://x.example.com/w', client_id='c', scim_token=TOKEN
        )

    def _post_groups(self, body):
        return self.client.post(
            reverse('iam:scim-groups'),
            data=json.dumps(body),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )

    def _patch_groups(self, ident, body):
        return self.client.patch(
            reverse('iam:scim-group-detail', kwargs={'display': ident}),
            data=json.dumps(body),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )

    def test_post_creates_registry_row_with_id_and_201(self) -> None:
        response = self._post_groups({'displayName': 'team-new', 'externalId': 'ext-1'})
        self.assertEqual(response.status_code, 201, response.content[:200])
        body = response.json()
        row = IamScimGroupMapping.objects.get(idp=self.idp, external_id='ext-1')
        self.assertEqual(body['id'], str(row.pk))
        self.assertEqual(body['displayName'], 'team-new')

    def test_post_idempotent_repush_returns_200(self) -> None:
        self._post_groups({'displayName': 'team-a', 'externalId': 'ext-2'})
        again = self._post_groups({'displayName': 'team-a', 'externalId': 'ext-2'})
        self.assertEqual(again.status_code, 200, again.content[:200])
        self.assertEqual(IamScimGroupMapping.objects.filter(idp=self.idp, external_id='ext-2').count(), 1)

    def test_display_rename_follows(self) -> None:
        self._post_groups({'displayName': 'team-a', 'externalId': 'ext-3'})
        response = self._post_groups({'displayName': 'team-renamed', 'externalId': 'ext-3'})
        self.assertEqual(response.status_code, 200)
        row = IamScimGroupMapping.objects.get(idp=self.idp, external_id='ext-3')
        self.assertEqual(row.scim_group_display, 'team-renamed')

    def test_rename_to_taken_display_returns_409(self) -> None:
        self._post_groups({'displayName': 'a', 'externalId': 'x1'})
        self._post_groups({'displayName': 'b', 'externalId': 'x2'})
        response = self._post_groups({'displayName': 'a', 'externalId': 'x2'})
        self.assertEqual(response.status_code, 409, response.content[:200])

    def test_patch_by_numeric_id_and_by_display_both_resolve(self) -> None:
        self._post_groups({'displayName': 'g1', 'externalId': 'y1'})
        row = IamScimGroupMapping.objects.get(idp=self.idp, external_id='y1')
        by_id = self._patch_groups(str(row.pk), {'displayName': 'g1', 'Operations': []})
        self.assertEqual(by_id.status_code, 204, by_id.content[:200])
        by_display = self._patch_groups('g1', {'displayName': 'g1', 'Operations': []})
        self.assertEqual(by_display.status_code, 204)

    def test_patch_renames_via_display(self) -> None:
        self._post_groups({'displayName': 'old', 'externalId': 'z1'})
        response = self._patch_groups('old', {'displayName': 'new-name', 'Operations': []})
        self.assertEqual(response.status_code, 204, response.content[:200])
        row = IamScimGroupMapping.objects.get(idp=self.idp, external_id='z1')
        self.assertEqual(row.scim_group_display, 'new-name')

    def test_unit_target_add_remove_toggles_unit_members(self) -> None:
        unit = create_unit(self.org, '交付部')
        IamScimGroupMapping.objects.create(idp=self.idp, scim_group_display='dept-grp', unit=unit)
        member = UserFactory(email='unit-member@example.com', active_organization=self.org)
        set_member(member, self.org, role='annotator')

        added = self._patch_groups(
            'dept-grp',
            {
                'displayName': 'dept-grp',
                'Operations': [{'op': 'add', 'path': 'members', 'value': [{'value': member.pk}]}],
            },
        )
        self.assertEqual(added.status_code, 204, added.content[:300])
        from iam.models import IamUnitMember

        row = IamUnitMember.objects.get(unit=unit, user=member)
        self.assertEqual(row.source, 'scim')

        # 既有 manual 行不被 Add 覆盖来源
        manual_user = UserFactory(email='manual@example.com', active_organization=self.org)
        set_member(manual_user, self.org, role='annotator')
        IamUnitMember.objects.create(unit=unit, user=manual_user, source='manual')
        self._patch_groups(
            'dept-grp',
            {
                'displayName': 'dept-grp',
                'Operations': [{'op': 'add', 'path': 'members', 'value': [{'value': manual_user.pk}]}],
            },
        )
        self.assertEqual(IamUnitMember.objects.get(unit=unit, user=manual_user).source, 'manual')

        # Remove 只删 scim 来源行：manual 保留
        removed = self._patch_groups(
            'dept-grp',
            {
                'displayName': 'dept-grp',
                'Operations': [
                    {'op': 'remove', 'path': 'members', 'value': [{'value': member.pk}, {'value': manual_user.pk}]}
                ],
            },
        )
        self.assertEqual(removed.status_code, 204, removed.content[:300])
        self.assertFalse(IamUnitMember.objects.filter(unit=unit, user=member).exists())
        self.assertTrue(IamUnitMember.objects.filter(unit=unit, user=manual_user).exists())

    def test_capitalized_ops_still_work(self) -> None:
        """大小写不敏感语义回归（Entra 发送 Replace/Add/Remove）。"""
        unit = create_unit(self.org, '交付部')
        IamScimGroupMapping.objects.create(idp=self.idp, scim_group_display='cap-grp', unit=unit)
        member = UserFactory(email='cap@example.com', active_organization=self.org)
        set_member(member, self.org, role='annotator')
        from iam.models import IamUnitMember

        added = self._patch_groups(
            'cap-grp',
            {
                'displayName': 'cap-grp',
                'Operations': [{'op': 'Add', 'path': 'members', 'value': [{'value': member.pk}]}],
            },
        )
        self.assertEqual(added.status_code, 204, added.content[:300])
        self.assertTrue(IamUnitMember.objects.filter(unit=unit, user=member, source='scim').exists())
        removed = self._patch_groups(
            'cap-grp',
            {
                'displayName': 'cap-grp',
                'Operations': [{'op': 'Remove', 'path': 'members', 'value': [{'value': member.pk}]}],
            },
        )
        self.assertEqual(removed.status_code, 204)
        self.assertFalse(IamUnitMember.objects.filter(unit=unit, user=member).exists())

    def test_unmapped_group_members_noop(self) -> None:
        """未配置映射的注册行幂等吃下成员操作（IdP 会推平台不关心的组）。"""
        self._post_groups({'displayName': 'ignored-grp', 'externalId': 'n1'})
        member = UserFactory(email='ignored@example.com', active_organization=self.org)
        set_member(member, self.org, role='annotator')
        response = self._patch_groups(
            'ignored-grp',
            {
                'displayName': 'ignored-grp',
                'Operations': [{'op': 'add', 'path': 'members', 'value': [{'value': member.pk}]}],
            },
        )
        self.assertEqual(response.status_code, 204, response.content[:300])


class RegistryMinorFixTests(APITestCase):
    """评审 Minor：M6 PATCH 路径 409、M7 create 竞态 IntegrityError。"""

    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.idp = ScimGroupRegistryTests._idp(self.org)
        self.project = ProjectFactory(organization=self.org)

    def _post(self, body):
        return self.client.post(
            reverse('iam:scim-groups'),
            data=json.dumps(body),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )

    def _patch(self, ident, body):
        return self.client.patch(
            reverse('iam:scim-group-detail', kwargs={'display': ident}),
            data=json.dumps(body),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )

    def test_m6_patch_rename_to_taken_display_returns_409(self) -> None:
        """M6：PATCH 改名撞唯一约束也须 409（此前只测了 POST 路径）。"""
        self._post({'displayName': 'a', 'externalId': 'x1'})
        self._post({'displayName': 'b', 'externalId': 'x2'})
        response = self._patch('b', {'displayName': 'a', 'Operations': []})
        self.assertEqual(response.status_code, 409, response.content[:200])

    def test_m7_create_race_integrity_error_returns_409(self) -> None:
        """M7：resolve 落空与 create 之间被并发抢先时，IntegrityError 须转 409 而非 500。"""
        from unittest.mock import patch

        self._post({'displayName': 'taken', 'externalId': 'e1'})
        # 模拟竞态窗口：resolve 返回 None（miss）而 create 撞同 display 唯一约束
        with patch('iam.scim_groups.resolve_group', return_value=None):
            response = self._post({'displayName': 'taken', 'externalId': 'e2'})
        self.assertEqual(response.status_code, 409, response.content[:200])
