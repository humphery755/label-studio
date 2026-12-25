"""discovery：抓取 .well-known、解析四端点、TTL 缓存、失败上抛。"""

from unittest import mock

from django.test import TestCase

from iam.models import IamIdentityProvider
from iam.oidc_discovery import DiscoveryError, get_endpoints
from iam import oidc_discovery
from organizations.tests.factories import OrganizationFactory

DOC = {
    'authorization_endpoint': 'https://idp/auth',
    'token_endpoint': 'https://idp/token',
    'userinfo_endpoint': 'https://idp/userinfo',
    'jwks_uri': 'https://idp/jwks',
}


class DiscoveryTests(TestCase):
    def setUp(self):
        self.idp = IamIdentityProvider.objects.create(
            organization=OrganizationFactory(),
            discovery_url='https://idp/.well-known/openid-configuration',
            client_id='c',
        )
        self.addCleanup(oidc_discovery._CACHE.clear)

    def test_parses_all_four_endpoints(self):
        with mock.patch(
            'iam.oidc_discovery.requests.get', return_value=mock.Mock(status_code=200, json=lambda: DOC)
        ):
            endpoints = get_endpoints(self.idp)
        self.assertEqual(endpoints['token_endpoint'], 'https://idp/token')
        self.assertEqual(endpoints['userinfo_endpoint'], 'https://idp/userinfo')
        self.assertEqual(endpoints['jwks_endpoint'], 'https://idp/jwks')

    def test_missing_endpoint_key_raises(self):
        doc = {'authorization_endpoint': 'https://idp/auth', 'token_endpoint': 'https://idp/token'}
        with mock.patch(
            'iam.oidc_discovery.requests.get', return_value=mock.Mock(status_code=200, json=lambda: doc)
        ):
            with self.assertRaises(DiscoveryError):
                get_endpoints(self.idp, force=True)

    def test_non_200_raises(self):
        with mock.patch(
            'iam.oidc_discovery.requests.get', return_value=mock.Mock(status_code=503, json=lambda: {})
        ):
            with self.assertRaises(DiscoveryError):
                get_endpoints(self.idp, force=True)

    def test_second_call_uses_cache(self):
        with mock.patch(
            'iam.oidc_discovery.requests.get', return_value=mock.Mock(status_code=200, json=lambda: DOC)
        ) as get:
            get_endpoints(self.idp)
            get_endpoints(self.idp)
        self.assertEqual(get.call_count, 1)
