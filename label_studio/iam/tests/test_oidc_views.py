"""OIDC 视图：发起重定向、state 校验（含跨 org 拒绝）、denied 渲染。

callback 的 token 交换层（get_token/verify_token/get_userinfo）全 mock，落地逻辑不 mock。
"""

from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.test import TestCase
from django.urls import reverse

from iam.models import IamIdentityProvider
from organizations.tests.factories import OrganizationFactory

DISCOVERY = {
    'authorization_endpoint': 'https://idp/auth',
    'token_endpoint': 'https://idp/token',
    'userinfo_endpoint': 'https://idp/userinfo',
    'jwks_endpoint': 'https://idp/jwks',
}


class OidcLoginViewTests(TestCase):
    def setUp(self):
        self.org = OrganizationFactory()
        IamIdentityProvider.objects.create(
            organization=self.org,
            discovery_url='https://idp/.well-known/openid-configuration',
            client_id='ls',
            client_secret='secret',
        )

    def test_login_redirects_to_idp_with_pkce_and_state(self):
        with mock.patch('iam.oidc_discovery.get_endpoints', return_value=DISCOVERY):
            response = self.client.get(reverse('iam:iam-oidc-login', kwargs={'org_pk': self.org.pk}))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith('https://idp/auth'))
        self.assertIn('code_challenge=', response['Location'])
        self.assertIn(f'S2-{self.org.pk}-', response['Location'])

    def test_login_unknown_org_404(self):
        response = self.client.get(reverse('iam:iam-oidc-login', kwargs={'org_pk': 99999}))
        self.assertEqual(response.status_code, 404)

    def test_login_org_without_idp_404(self):
        org2 = OrganizationFactory()
        response = self.client.get(reverse('iam:iam-oidc-login', kwargs={'org_pk': org2.pk}))
        self.assertEqual(response.status_code, 404)

    def test_login_discovery_failure_renders_error_not_500(self):
        from iam.oidc_discovery import DiscoveryError

        with mock.patch('iam.oidc_discovery.get_endpoints', side_effect=DiscoveryError('idp down')):
            response = self.client.get(reverse('iam:iam-oidc-login', kwargs={'org_pk': self.org.pk}))
        self.assertEqual(response.status_code, 502)


class OidcCallbackTests(TestCase):
    def setUp(self):
        self.org = OrganizationFactory()
        self.idp = IamIdentityProvider.objects.create(
            organization=self.org,
            discovery_url='https://idp/.well-known/openid-configuration',
            client_id='ls',
            client_secret='secret',
        )

    def _login_and_capture_state(self, org_pk) -> str:
        with mock.patch('iam.oidc_discovery.get_endpoints', return_value=DISCOVERY):
            resp = self.client.get(reverse('iam:iam-oidc-login', kwargs={'org_pk': org_pk}))
        return parse_qs(urlparse(resp['Location']).query)['state'][0]

    def _callback_url(self, state, org_pk=None):
        org_pk = org_pk or self.org.pk
        return reverse('iam:iam-oidc-callback', kwargs={'org_pk': org_pk}) + f'?code=x&state={state}'

    def test_callback_unknown_state_400(self):
        response = self.client.get(self._callback_url('S2-1-zzz'))
        self.assertEqual(response.status_code, 400)

    def test_callback_state_of_other_org_rejected(self):
        other_org = OrganizationFactory()
        IamIdentityProvider.objects.create(organization=other_org, discovery_url='https://y/y', client_id='c2')
        state = self._login_and_capture_state(self.org.pk)
        response = self.client.get(self._callback_url(state, org_pk=other_org.pk))
        self.assertEqual(response.status_code, 400)

    def test_callback_happy_path_logs_user_in_and_provisions_membership(self):
        """全链路：state 校验 → token 交换（mock）→ JIT 建号 → 登录会话建立。"""
        from organizations.models import OrganizationMember

        state = self._login_and_capture_state(self.org.pk)
        nonce = self.client.session['oidc_states'][state]['nonce']
        verifier = self.client.session['oidc_states'][state]['code_verifier']

        token_info = {'id_token': 'fake-id-token', 'access_token': 'fake-access-token'}
        payload = {'nonce': nonce}
        userinfo = {'sub': 'idp-sub-42', 'email': 'sso-user@example.com'}

        with (
            mock.patch('iam.oidc_discovery.get_endpoints', return_value=DISCOVERY),
            mock.patch('iam.oidc_views.IamOIDCBackend.get_token', return_value=token_info),
            mock.patch('iam.oidc_views.IamOIDCBackend.verify_token', return_value=payload),
            mock.patch('iam.oidc_views.IamOIDCBackend.get_userinfo', return_value=userinfo),
        ):
            response = self.client.get(self._callback_url(state))

        self.assertEqual(response.status_code, 302, getattr(response, 'context', None))
        self.assertEqual(response['Location'], '/projects/')
        # JIT 已建号并入组织
        member = OrganizationMember.objects.get(organization=self.org, user__email='sso-user@example.com')
        self.assertEqual(member.role_source, 'oidc')
        self.assertIsNotNone(member.approved_at)
        # 登录会话已建立
        self.assertIn('_auth_user_id', self.client.session)
        # state 已消费
        self.assertNotIn(state, self.client.session.get('oidc_states', {}))
