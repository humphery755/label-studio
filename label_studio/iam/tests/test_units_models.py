"""部门树三模型的基础行为：建行、唯一约束与级联（Spec §5.1-5.3）。"""

from django.db import IntegrityError
from django.test import TestCase
from iam.models import IamOrgUnit, IamUnitMember, IamUnitProjectLink
from organizations.tests.factories import OrganizationFactory
from projects.tests.factories import ProjectFactory
from users.tests.factories import UserFactory


class IamOrgUnitModelTests(TestCase):
    def test_create_unit_with_materialized_path(self) -> None:
        org = OrganizationFactory()
        root = IamOrgUnit.objects.create(organization=org, name='交付部', path='/交付部')
        child = IamOrgUnit.objects.create(organization=org, name='一科', path='/交付部/一科', parent=root)
        self.assertEqual(root.path, '/交付部')
        self.assertEqual(child.parent, root)
        self.assertEqual(str(root), '/交付部')
        self.assertEqual(str(child), '/交付部/一科')

    def test_unit_member_unique(self) -> None:
        org = OrganizationFactory()
        unit = IamOrgUnit.objects.create(organization=org, name='交付部', path='/交付部')
        user = UserFactory()
        IamUnitMember.objects.create(unit=unit, user=user, source='manual')
        with self.assertRaises(IntegrityError):
            IamUnitMember.objects.create(unit=unit, user=user, source='scim')

    def test_project_link_unique(self) -> None:
        org = OrganizationFactory()
        unit = IamOrgUnit.objects.create(organization=org, name='交付部', path='/交付部')
        project = ProjectFactory(organization=org)
        IamUnitProjectLink.objects.create(unit=unit, project=project)
        with self.assertRaises(IntegrityError):
            IamUnitProjectLink.objects.create(unit=unit, project=project)

    def test_user_delete_cascades_unit_members(self) -> None:
        """user 硬删后其部门成员行级联清除（设计 §6.2 唯一硬删路径）。"""
        org = OrganizationFactory()
        unit = IamOrgUnit.objects.create(organization=org, name='交付部', path='/交付部')
        user = UserFactory()
        IamUnitMember.objects.create(unit=unit, user=user, source='scim')
        user.delete()
        self.assertEqual(IamUnitMember.objects.filter(unit=unit).count(), 0)
