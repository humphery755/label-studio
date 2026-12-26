"""登录页在配置了 IdP 的组织存在时渲染 SSO 链接。"""

from django.test import TestCase
from django.urls import reverse

from iam.models import IamIdentityProvider
from organizations.tests.factories import OrganizationFactory


class LoginSsoEntryTests(TestCase):
    def test_sso_link_rendered_when_idp_configured(self):
        org = OrganizationFactory(title='Acme Corp')
        IamIdentityProvider.objects.create(organization=org, discovery_url='https://x/x', client_id='c')
        response = self.client.get(reverse('user-login'))
        self.assertContains(response, f'/oidc/{org.pk}/login/')
        self.assertContains(response, 'Acme Corp')

    def test_no_sso_link_without_idp(self):
        OrganizationFactory()
        response = self.client.get(reverse('user-login'))
        self.assertNotContains(response, '/oidc/')
