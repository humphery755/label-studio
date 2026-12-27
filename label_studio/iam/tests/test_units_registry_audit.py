"""M2/U6：组注册表与 claim 扩展、审计事件模型（Spec §5.4-5.6）。"""

from django.db import IntegrityError
from django.test import TestCase
from iam.audit import record
from iam.models import (
    IamAuditEvent,
    IamClaimRoleMapping,
    IamIdentityProvider,
    IamOrgUnit,
    IamScimGroupMapping,
)
from iam.units import create_unit, delete_unit
from organizations.tests.factories import OrganizationFactory
from rest_framework.exceptions import ValidationError


class GroupRegistryModelTests(TestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.idp = IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c'
        )

    def test_external_id_unique_per_idp(self) -> None:
        IamScimGroupMapping.objects.create(idp=self.idp, scim_group_display='a', external_id='grp-1')
        with self.assertRaises(IntegrityError):
            IamScimGroupMapping.objects.create(idp=self.idp, scim_group_display='b', external_id='grp-1')

    def test_project_and_unit_both_nullable(self) -> None:
        row = IamScimGroupMapping.objects.create(idp=self.idp, scim_group_display='unmapped')
        self.assertIsNone(row.project)
        self.assertIsNone(row.unit)

    def test_unit_target_f(self) -> None:
        unit = create_unit(self.org, '交付部')
        row = IamScimGroupMapping.objects.create(
            idp=self.idp, scim_group_display='grp', unit=unit, external_id='e1'
        )
        self.assertEqual(row.unit, unit)
        self.assertEqual(str(row), 'grp → unit#1')


class ClaimUnitMappingTests(TestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.idp = IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c'
        )
        self.unit = create_unit(self.org, '交付部')

    def test_role_nullable_and_unit_target(self) -> None:
        row = IamClaimRoleMapping.objects.create(
            idp=self.idp, claim_name='groups', claim_value='dept-a', role=None, unit=self.unit
        )
        self.assertIsNone(row.role)
        self.assertEqual(row.unit, self.unit)

    def test_clean_rejects_role_and_unit_both_empty(self) -> None:
        row = IamClaimRoleMapping(idp=self.idp, claim_name='groups', claim_value='dept-a', role=None, unit=None)
        with self.assertRaises(ValidationError):
            row.clean()


class DeleteUnitGuardTests(TestCase):
    def test_delete_with_group_binding_rejected(self) -> None:
        org = OrganizationFactory()
        idp = IamIdentityProvider.objects.create(organization=org, discovery_url='https://x.example.com/w', client_id='c')
        unit = create_unit(org, '交付部')
        IamScimGroupMapping.objects.create(idp=idp, scim_group_display='grp', unit=unit)
        with self.assertRaises(ValidationError):
            delete_unit(unit)

    def test_delete_with_claim_binding_rejected(self) -> None:
        org = OrganizationFactory()
        idp = IamIdentityProvider.objects.create(organization=org, discovery_url='https://x.example.com/w', client_id='c')
        unit = create_unit(org, '交付部')
        IamClaimRoleMapping.objects.create(
            idp=idp, claim_name='groups', claim_value='dept-a', role='admin', unit=unit
        )
        with self.assertRaises(ValidationError):
            delete_unit(unit)


class AuditEventModelTests(TestCase):
    def test_record_writes_full_shape(self) -> None:
        org = OrganizationFactory()
        user_pk = None
        record(org.pk, 'unit_create', source='manual', user_id=user_pk, rule='/交付部(#1)', detail={'path': '/交付部'})
        row = IamAuditEvent.objects.get(organization=org)
        self.assertEqual(row.event, 'unit_create')
        self.assertEqual(row.source, 'manual')
        self.assertEqual(row.rule, '/交付部(#1)')
        self.assertEqual(row.detail, {'path': '/交付部'})
        self.assertIsNone(row.user)

    def test_events_ordered_newest_first(self) -> None:
        org = OrganizationFactory()
        for i in range(3):
            record(org.pk, 'unit_create', source='manual', rule=f'r{i}')
        asc = list(IamAuditEvent.objects.filter(organization=org).values_list('pk', flat=True))
        self.assertEqual(asc, sorted(asc))
        desc = list(
            IamAuditEvent.objects.filter(organization=org).order_by('-pk').values_list('pk', flat=True)
        )
        self.assertEqual(desc, sorted(desc, reverse=True))
