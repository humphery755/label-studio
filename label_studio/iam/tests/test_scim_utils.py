"""SCIM 鉴权与 RFC 7644 错误形状。"""

from django.test import TestCase

from iam.models import IamIdentityProvider
from iam.scim_utils import scim_bearer_auth, scim_error
from organizations.tests.factories import OrganizationFactory


class ScimErrorTests(TestCase):
    def test_error_shape_is_rfc7644(self):
        response = scim_error(401, 'token 无效')
        import json

        body = json.loads(response.content)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(body['schemas'], ['urn:ietf:params:scim:schemas:error:2.0'])
        self.assertEqual(body['status'], '401')
        self.assertEqual(body['detail'], 'token 无效')


class ScimBearerAuthTests(TestCase):
    def setUp(self):
        self.org = OrganizationFactory()
        self.idp = IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c', scim_token='tok-abc123'
        )

    def _request(self, token):
        from django.test import RequestFactory

        request = RequestFactory().get('/scim/v2/Users/', HTTP_AUTHORIZATION=f'Bearer {token}' if token else '')
        return request

    def test_valid_token_returns_idp(self):
        self.assertEqual(scim_bearer_auth(self._request('tok-abc123')), self.idp)

    def test_wrong_token_returns_none(self):
        self.assertIsNone(scim_bearer_auth(self._request('tok-other')))

    def test_empty_token_config_returns_none(self):
        self.idp.scim_token = ''
        self.idp.save(update_fields=['scim_token'])
        self.assertIsNone(scim_bearer_auth(self._request('anything')))

    def test_missing_header_returns_none(self):
        self.assertIsNone(scim_bearer_auth(self._request(None)))
