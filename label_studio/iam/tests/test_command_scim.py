"""iam_scim_token 运维命令：生成/重置组织的 SCIM Bearer token。"""

from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from iam.models import IamIdentityProvider
from organizations.tests.factories import OrganizationFactory
from users.tests.factories import UserFactory


def run(email: str, **options) -> str:
    out = StringIO()
    call_command('iam_scim_token', email, stdout=out, **options)
    return out.getvalue()


class IamScimTokenCommandTests(TestCase):
    def setUp(self):
        self.org = OrganizationFactory()
        IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c'
        )
        self.admin = UserFactory(email='admin@example.com', active_organization=self.org)

    def test_generates_and_stores_token(self):
        output = run(self.admin.email)
        self.idp = IamIdentityProvider.objects.get(organization=self.org)
        self.assertTrue(self.idp.scim_token)
        self.assertNotIn('.', self.idp.scim_token)
        self.assertIn(self.idp.scim_token, output)

    def test_repeat_call_keeps_existing_token(self):
        run(self.admin.email)
        first = IamIdentityProvider.objects.get(organization=self.org).scim_token
        run(self.admin.email)
        second = IamIdentityProvider.objects.get(organization=self.org).scim_token
        self.assertEqual(first, second)

    def test_reset_regenerates(self):
        run(self.admin.email)
        first = IamIdentityProvider.objects.get(organization=self.org).scim_token
        run(self.admin.email, reset=True)
        second = IamIdentityProvider.objects.get(organization=self.org).scim_token
        self.assertNotEqual(first, second)

    def test_org_without_idp_raises(self):
        admin = UserFactory(email='plain@example.com')
        with self.assertRaises(CommandError):
            run(admin.email)

    def test_unknown_email_raises(self):
        with self.assertRaises(CommandError):
            run('nobody@example.com')
