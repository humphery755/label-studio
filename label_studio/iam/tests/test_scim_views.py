"""SCIM Users 端点：Bearer 鉴权、幂等 POST、filter 子集、软删与保护（Spec §5.3）。

协议层外呼为零（无 token 交换），全部真实落地逻辑。
"""

import json

from django.test import TestCase
from django.urls import reverse
from iam.models import IamIdentityProvider
from iam.roles import Role
from organizations.models import OrganizationMember
from organizations.tests.factories import OrganizationFactory
from users.tests.factories import UserFactory

TOKEN = 'scim-token-abc123'


class ScimUsersBase(TestCase):
    def setUp(self):
        self.org = OrganizationFactory()
        self.idp = IamIdentityProvider.objects.create(
            organization=self.org,
            discovery_url='https://idp.example.com/w',
            client_id='c',
            scim_token=TOKEN,
        )

    def _post(self, path, data, token=TOKEN):
        return self.client.post(
            path, data=json.dumps(data), content_type='application/scim+json', HTTP_AUTHORIZATION=f'Bearer {token}'
        )

    def _get(self, path, token=TOKEN):
        return self.client.get(path, HTTP_AUTHORIZATION=f'Bearer {token}')

    def _patch(self, path, data, token=TOKEN):
        return self.client.patch(
            path, data=json.dumps(data), content_type='application/scim+json', HTTP_AUTHORIZATION=f'Bearer {token}'
        )

    def _delete(self, path, token=TOKEN):
        return self.client.delete(path, HTTP_AUTHORIZATION=f'Bearer {token}')


class ScimAuthTests(ScimUsersBase):
    def test_wrong_token_401_with_scim_error_schema(self):
        response = self._get(reverse('iam:scim-users'), token='wrong')
        self.assertEqual(response.status_code, 401)
        body = json.loads(response.content)
        self.assertEqual(body['schemas'], ['urn:ietf:params:scim:schemas:error:2.0'])
        self.assertEqual(body['status'], '401')

    def test_scim_disabled_404_when_no_token_configured(self):
        self.idp.scim_token = ''
        self.idp.save(update_fields=['scim_token'])
        response = self._get(reverse('iam:scim-users'))
        self.assertEqual(response.status_code, 404)


class ScimUserCreateTests(ScimUsersBase):
    def _users_url(self):
        return reverse('iam:scim-users')

    def test_post_creates_user_with_membership(self):
        response = self._post(
            self._users_url(), {'schemas': ['urn:...:User'], 'userName': 'new@example.com', 'externalId': 'idp-42'}
        )
        self.assertEqual(response.status_code, 201)
        body = json.loads(response.content)
        self.assertEqual(body['userName'], 'new@example.com')
        self.assertEqual(body['externalId'], 'idp-42')
        self.assertTrue(body['active'])
        member = OrganizationMember.objects.get(user__email='new@example.com', organization=self.org)
        self.assertEqual(member.role_source, 'scim')
        self.assertIsNotNone(member.approved_at)

    def test_post_existing_email_is_idempotent_200(self):
        UserFactory(email='known@example.com')
        first = self._post(self._users_url(), {'userName': 'known@example.com'})
        second = self._post(self._users_url(), {'userName': 'known@example.com'})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(json.loads(first.content)['id'], json.loads(second.content)['id'])

    def test_post_without_email_400_scim_error(self):
        response = self._post(self._users_url(), {'externalId': 'x'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(json.loads(response.content)['status'], '400')


class ScimUserFilterTests(ScimUsersBase):
    def _users_url(self):
        return reverse('iam:scim-users')

    def test_filter_by_user_name_eq(self):
        target = UserFactory(email='find@example.com')
        response = self._get(self._users_url() + '?filter=' + 'userName%20eq%20%22find%40example.com%22')
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertEqual(body['totalResults'], 1)
        self.assertEqual(body['itemsPerPage'], 1)
        self.assertEqual(body['Resources'][0]['id'], str(target.pk))

    def test_get_users_without_filter_returns_full_list(self):
        # IdP discover/全量拉取（Authentik SCIM outbound 不发 filter）：返回组织全部活跃成员
        from iam.tests.utils import set_member

        m1 = UserFactory(email='list-a@example.com')
        set_member(m1, self.org, role=Role.ANNOTATOR)
        m2 = UserFactory(email='list-b@example.com')
        set_member(m2, self.org, role=Role.ANNOTATOR)
        response = self._get(self._users_url())
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertEqual(body['itemsPerPage'], body['totalResults'])
        usernames = {r['userName'] for r in body['Resources']}
        self.assertIn('list-a@example.com', usernames)
        self.assertIn('list-b@example.com', usernames)

    def test_filter_by_external_id_eq(self):
        from users.models import User

        self._post(self._users_url(), {'userName': 'e@example.com', 'externalId': 'idp-77'})
        user = User.objects.get(email='e@example.com')
        response = self._get(self._users_url() + '?filter=' + f'externalId%20eq%20%22{user.pk}%22')
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertEqual(body['totalResults'], 1)
        self.assertEqual(body['Resources'][0]['externalId'], 'idp-77')

    def test_filter_no_match_returns_empty_list(self):
        response = self._get(self._users_url() + '?filter=' + 'userName%20eq%20%22nobody%40example.com%22')
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertEqual(body['totalResults'], 0)
        self.assertEqual(body['Resources'], [])

    def test_filter_unsupported_400(self):
        response = self._get(self._users_url() + '?filter=' + 'userName%20co%20%22x%22')
        self.assertEqual(response.status_code, 400)


class ScimUserLifecycleTests(ScimUsersBase):
    def _user_url(self, user_pk):
        return reverse('iam:scim-user-detail', kwargs={'user_id': user_pk})

    def test_get_unknown_user_404_scim_error(self):
        response = self._get(self._user_url(99999))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(json.loads(response.content)['status'], '404')

    def test_patch_active_false_soft_deletes_membership(self):
        from iam.tests.utils import set_member

        target = UserFactory(email='gone@example.com')
        set_member(target, self.org, role=Role.ANNOTATOR)
        response = self._patch(
            self._user_url(target.pk),
            {'schemas': ['urn:...:PatchOp'], 'Operations': [{'op': 'replace', 'value': {'active': False}}]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(json.loads(response.content)['active'])
        member = OrganizationMember.objects.get(user=target, organization=self.org)
        self.assertIsNotNone(member.deleted_at)

    def test_put_updates_active_same_email(self):
        # Authentik update 路径：PUT 全量更新（userName 与既有邮箱一致 → 采纳 active）
        from iam.tests.utils import set_member

        u = UserFactory(email='put-a@example.com')
        set_member(u, self.org, role=Role.ANNOTATOR)
        response = self.client.put(
            reverse('iam:scim-user-detail', kwargs={'user_id': u.pk}),
            data=json.dumps({'userName': 'put-a@example.com', 'active': False}),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(response.status_code, 200, response.content[:200])
        from organizations.models import OrganizationMember
        member = OrganizationMember.objects.get(user=u, organization=self.org)
        self.assertIsNotNone(member.deleted_at)

    def test_put_unknown_user_404(self):
        response = self.client.put(
            reverse('iam:scim-user-detail', kwargs={'user_id': 999999}),
            data=json.dumps({'userName': 'x@example.com', 'active': True}),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(response.status_code, 404)

    def test_service_provider_config_endpoint(self):
        # Authentik SCIM client 初始化端点：能力声明
        response = self._get('/scim/v2/ServiceProviderConfig/')
        self.assertEqual(response.status_code, 200, response.content[:200])
        body = json.loads(response.content)
        self.assertIn('urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig', body['schemas'])
        self.assertTrue(body['patch']['supported'])

    def test_delete_is_204_and_idempotent(self):
        from iam.tests.utils import set_member

        target = UserFactory(email='deleted@example.com')
        set_member(target, self.org, role=Role.ANNOTATOR)
        first = self._delete(self._user_url(target.pk))
        second = self._delete(self._user_url(target.pk))
        self.assertEqual(first.status_code, 204)
        self.assertEqual(second.status_code, 204)

    def test_last_admin_protection_returns_400_not_500(self):
        admin = self.org.created_by  # 组织唯一 admin
        response = self._delete(self._user_url(admin.pk))
        self.assertEqual(response.status_code, 400)
        body = json.loads(response.content)
        self.assertIn('最后一名管理员', body['detail'])
        member = OrganizationMember.objects.get(user=admin, organization=self.org)
        self.assertEqual(member.role, Role.ADMIN)


class ScimGroupsTests(ScimUsersBase):
    def setUp(self):
        super().setUp()
        from iam.models import IamScimGroupMapping
        from iam.tests.utils import set_member
        from projects.tests.factories import ProjectFactory

        self.project = ProjectFactory(organization=self.org)
        self.mapping = IamScimGroupMapping.objects.create(
            idp=self.idp, scim_group_display='team-a', project=self.project
        )
        self.member = UserFactory(email='grp-member@example.com')
        set_member(self.member, self.org, role=Role.ANNOTATOR)
        self.outsider = UserFactory(email='grp-outsider@example.com')

    def _groups_url(self):
        return reverse('iam:scim-groups')

    def test_post_group_enables_project_membership(self):
        from projects.models import ProjectMember

        response = self._post(self._groups_url(), {'displayName': 'team-a', 'members': [{'value': self.member.pk}]})
        # setUp 已注册 team-a：POST 命中存量行 → 幂等 200（注册表语义，Spec §7.1）
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.assertTrue(ProjectMember.objects.filter(project=self.project, user=self.member, enabled=True).exists())

    def test_post_unmapped_display_is_ignored_idempotently(self):
        from projects.models import ProjectMember

        response = self._post(
            self._groups_url(), {'displayName': 'unmapped-team', 'members': [{'value': self.member.pk}]}
        )
        # [iam] 注册表语义：未映射组首次 POST 也注册为行（201），members no-op；重推 200
        self.assertEqual(response.status_code, 201)
        response2 = self._post(
            self._groups_url(), {'displayName': 'unmapped-team', 'members': [{'value': self.member.pk}]}
        )
        self.assertEqual(response2.status_code, 200)
        self.assertFalse(ProjectMember.objects.filter(project=self.project, user=self.member).exists())

    def test_post_non_member_user_is_skipped(self):
        from projects.models import ProjectMember

        response = self._post(self._groups_url(), {'displayName': 'team-a', 'members': [{'value': self.outsider.pk}]})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ProjectMember.objects.filter(project=self.project, user=self.outsider).exists())

    def test_patch_remove_disables_membership(self):
        from projects.models import ProjectMember

        ProjectMember.objects.create(project=self.project, user=self.member, enabled=True)
        response = self.client.patch(
            self._groups_url(),
            data=json.dumps(
                {
                    'displayName': 'team-a',
                    'Operations': [{'op': 'remove', 'path': 'members', 'value': [{'value': self.member.pk}]}],
                }
            ),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(response.status_code, 204, response.content[:200])
        member = ProjectMember.objects.get(project=self.project, user=self.member)
        self.assertFalse(member.enabled)

    def test_get_group_returns_mapping_state(self):
        from projects.models import ProjectMember

        ProjectMember.objects.create(project=self.project, user=self.member, enabled=True)
        response = self._get(reverse('iam:scim-group-detail', kwargs={'display': 'team-a'}))
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertEqual(body['displayName'], 'team-a')
        self.assertIn('id', body)

    def test_put_group_creates_unmapped_row(self):
        # Authentik 组更新路径：PUT 未注册组 → 注册行 201（映射为空，后续 UI 绑定）
        from iam.models import IamScimGroupMapping

        response = self.client.put(
            self._groups_url(),
            data=json.dumps({'displayName': 'put-new-team', 'members': []}),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(response.status_code, 201, response.content[:200])
        self.assertTrue(
            IamScimGroupMapping.objects.filter(idp=self.idp, scim_group_display='put-new-team').exists()
        )

    def test_put_group_renames_existing(self):
        # PUT 已注册组：displayName 变化 → 跟随更新
        response = self.client.put(
            reverse('iam:scim-group-detail', kwargs={'display': 'team-a'}),
            data=json.dumps({'displayName': 'team-a-renamed', 'externalId': 'ext-1', 'members': []}),
            content_type='application/scim+json',
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.mapping.refresh_from_db()
        self.assertEqual(self.mapping.scim_group_display, 'team-a-renamed')
        self.assertEqual(self.mapping.external_id, 'ext-1')

    def test_delete_group_removes_mapping_row(self):
        # 平台删项目组 → Authentik 删组 → SCIM DELETE：注册/映射行删除，204
        from iam.models import IamScimGroupMapping

        response = self.client.delete(
            reverse('iam:scim-group-detail', kwargs={'display': 'team-a'}),
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(response.status_code, 204, response.content[:200])
        self.assertFalse(IamScimGroupMapping.objects.filter(pk=self.mapping.pk).exists())

    def test_delete_unknown_group_is_idempotent_204(self):
        # 不存在视为已删除（与 Users DELETE 幂等语义一致，IdP 重推不报错）
        response = self.client.delete(
            reverse('iam:scim-group-detail', kwargs={'display': 'no-such-team'}),
            HTTP_AUTHORIZATION=f'Bearer {TOKEN}',
        )
        self.assertEqual(response.status_code, 204, response.content[:200])
