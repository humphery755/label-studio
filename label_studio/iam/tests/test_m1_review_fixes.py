"""M1 终审修复的回归测试（评审 Important #1-#6）。"""

from unittest import mock

from django.test import TestCase
from django.urls import reverse
from iam.models import IamClaimRoleMapping, IamIdentityProvider
from iam.roles import Role
from organizations.tests.factories import OrganizationFactory
from users.tests.factories import UserFactory

DISCOVERY = {
    'authorization_endpoint': 'https://idp/auth',
    'token_endpoint': 'https://idp/token',
    'userinfo_endpoint': 'https://idp/userinfo',
    'jwks_endpoint': 'https://idp/jwks',
}


class AdminSecretPreservationTests(TestCase):
    """评审 Important #1：admin 表单留空保存不得清空既有密钥（PasswordInput 不回显）。"""

    def setUp(self):
        self.org = OrganizationFactory()
        self.idp = IamIdentityProvider.objects.create(
            organization=self.org,
            discovery_url='https://idp/x',
            client_id='c',
            client_secret='secret-orig',
            scim_token='scim-orig',
        )

    def _form_data(self, **overrides):
        data = {
            'organization': self.org.pk,
            'discovery_url': 'https://idp.example.com/.well-known/x',
            'client_id': 'c',
            'client_secret': '',
            'scopes': 'openid profile email',
            'use_pkce': 'on',
            'default_role': Role.ANNOTATOR,
            'jit_enabled': 'on',
            'scim_token': '',
        }
        data.update(overrides)
        return data

    def test_blank_secret_preserves_existing(self):
        from iam.admin import IamIdentityProviderAdminForm

        form = IamIdentityProviderAdminForm(instance=self.idp, data=self._form_data())
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.idp.refresh_from_db()
        self.assertEqual(self.idp.client_secret, 'secret-orig')
        self.assertEqual(self.idp.scim_token, 'scim-orig')

    def test_filled_secret_overwrites(self):
        from iam.admin import IamIdentityProviderAdminForm

        form = IamIdentityProviderAdminForm(
            instance=self.idp, data=self._form_data(client_secret='secret-new', scim_token='scim-new')
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.idp.refresh_from_db()
        self.assertEqual(self.idp.client_secret, 'secret-new')
        self.assertEqual(self.idp.scim_token, 'scim-new')


class NoPkceLoginTests(TestCase):
    """评审 Important #2：use_pkce=False 的组织能正常发起登录（不再 AssertionError 500）。"""

    def test_login_without_pkce_redirects_without_challenge(self):
        org = OrganizationFactory()
        IamIdentityProvider.objects.create(
            organization=org,
            discovery_url='https://idp/.well-known/x',
            client_id='c',
            use_pkce=False,
        )
        with mock.patch('iam.oidc_discovery.get_endpoints', return_value=DISCOVERY):
            response = self.client.get(reverse('iam:iam-oidc-login', kwargs={'org_pk': org.pk}))
        self.assertEqual(response.status_code, 302)
        self.assertNotIn('code_challenge', response['Location'])


class DiscoveryBadBodyTests(TestCase):
    """评审 Important #3：discovery 200 但 body 非 JSON/非 dict → denied 页而非 500。"""

    def test_non_json_body_renders_denied(self):
        from iam.oidc_discovery import DiscoveryError

        org = OrganizationFactory()
        IamIdentityProvider.objects.create(organization=org, discovery_url='https://idp/.well-known/x', client_id='c')
        bad = mock.Mock(status_code=200)
        bad.json.side_effect = ValueError('not json')
        with mock.patch('iam.oidc_discovery.requests.get', return_value=bad):
            with mock.patch('iam.oidc_discovery.get_endpoints', side_effect=DiscoveryError('bad body')):
                response = self.client.get(reverse('iam:iam-oidc-login', kwargs={'org_pk': org.pk}))
        self.assertEqual(response.status_code, 502)


class LastAdminLoginTests(TestCase):
    """评审 Important #4：set_membership 保护触发时 denied 页而非 500。"""

    def _callback_flow(self, idp_role_mapping=None):
        org = OrganizationFactory()
        idp = IamIdentityProvider.objects.create(
            organization=org, discovery_url='https://idp/.well-known/x', client_id='c'
        )
        if idp_role_mapping:
            IamClaimRoleMapping.objects.create(idp=idp, claim_name='groups', claim_value='ls-admins', role=Role.ADMIN)
        with mock.patch('iam.oidc_discovery.get_endpoints', return_value=DISCOVERY):
            resp = self.client.get(reverse('iam:iam-oidc-login', kwargs={'org_pk': org.pk}))
        from urllib.parse import parse_qs, urlparse

        state = parse_qs(urlparse(resp['Location']).query)['state'][0]
        token_info = {'id_token': 'it', 'access_token': 'at'}
        payload = {'nonce': self.client.session['oidc_states'][state]['nonce']}
        # 组织只有 created_by 一个 admin，且默认角色映射会把他降为 annotator → 保护触发
        userinfo = {'sub': 's', 'email': org.created_by.email}
        with (
            mock.patch('iam.oidc_discovery.get_endpoints', return_value=DISCOVERY),
            mock.patch('iam.oidc_views.IamOIDCBackend.get_token', return_value=token_info),
            mock.patch('iam.oidc_views.IamOIDCBackend.verify_token', return_value=payload),
            mock.patch('iam.oidc_views.IamOIDCBackend.get_userinfo', return_value=userinfo),
        ):
            return self.client.get(
                reverse('iam:iam-oidc-callback', kwargs={'org_pk': org.pk}) + f'?code=x&state={state}'
            )

    def test_last_admin_protection_renders_denied_not_500(self):
        """唯一 admin 经 OIDC 被映射降级 → 保护 ValidationError → 403 denied 页。"""
        response = self._callback_flow()
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, '无法通过企业账号登录', status_code=403)


class EmailCaseTests(TestCase):
    """评审 Important #5：email 大小写变体应复用既有账号而非建影子账号。"""

    def test_case_variant_reuses_existing_user(self):
        from iam.oidc_provisioning import provision_oidc_user
        from organizations.models import OrganizationMember

        org = OrganizationFactory()
        idp = IamIdentityProvider.objects.create(organization=org, discovery_url='https://idp/x', client_id='c')
        UserFactory(email='jane.doe@example.com')
        user, created, _effect = provision_oidc_user({'sub': 's', 'email': 'Jane.Doe@example.com'}, idp)
        self.assertFalse(created)
        self.assertEqual(user.email, 'jane.doe@example.com')
        self.assertTrue(OrganizationMember.objects.filter(user=user, organization=org).exists())


class SsoNextParamTests(TestCase):
    """评审 Important #6：SSO 链接携带的 next 经 state 传递，登录后回跳原页。"""

    def test_next_survives_oidc_roundtrip(self):
        from urllib.parse import parse_qs, urlparse

        from organizations.models import OrganizationMember

        org = OrganizationFactory()
        IamIdentityProvider.objects.create(organization=org, discovery_url='https://idp/.well-known/x', client_id='c')
        with mock.patch('iam.oidc_discovery.get_endpoints', return_value=DISCOVERY):
            resp = self.client.get(
                reverse('iam:iam-oidc-login', kwargs={'org_pk': org.pk}) + '?next=/settings/account'
            )
        state = parse_qs(urlparse(resp['Location']).query)['state'][0]
        session_entry = self.client.session['oidc_states'][state]
        self.assertEqual(session_entry['next'], '/settings/account')

        token_info = {'id_token': 'it', 'access_token': 'at'}
        payload = {'nonce': session_entry['nonce']}
        userinfo = {'sub': 's', 'email': 'sso-next@example.com'}
        with (
            mock.patch('iam.oidc_discovery.get_endpoints', return_value=DISCOVERY),
            mock.patch('iam.oidc_views.IamOIDCBackend.get_token', return_value=token_info),
            mock.patch('iam.oidc_views.IamOIDCBackend.verify_token', return_value=payload),
            mock.patch('iam.oidc_views.IamOIDCBackend.get_userinfo', return_value=userinfo),
        ):
            response = self.client.get(
                reverse('iam:iam-oidc-callback', kwargs={'org_pk': org.pk}) + f'?code=x&state={state}'
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/settings/account')
        self.assertTrue(
            OrganizationMember.objects.filter(user__email='sso-next@example.com', organization=org).exists()
        )
