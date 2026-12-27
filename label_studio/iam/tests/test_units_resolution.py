"""子树解析与部门项目访问判定（Spec §6）。"""

from django.test import TestCase
from iam.models import IamUnitMember, IamUnitProjectLink
from iam.units import create_unit, project_ids_for_user_via_units, subtree_unit_ids, user_has_unit_access
from organizations.tests.factories import OrganizationFactory
from projects.tests.factories import ProjectFactory
from users.tests.factories import UserFactory


def _tree(org):
    root = create_unit(org, '交付部')
    one = create_unit(org, '一科', parent=root)
    two = create_unit(org, '二科', parent=root)
    return root, one, two


class SubtreeResolutionTests(TestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.root, self.one, self.two = _tree(self.org)

    def test_subtree_includes_self_and_descendants(self) -> None:
        ids = subtree_unit_ids(self.org.pk, ['/交付部'])
        self.assertEqual(ids, {self.root.pk, self.one.pk, self.two.pk})

    def test_subtree_leaf_is_self_only(self) -> None:
        self.assertEqual(subtree_unit_ids(self.org.pk, ['/交付部/一科']), {self.one.pk})

    def test_subtree_match_with_underscore_and_percent_in_names(self) -> None:
        """ORM startswith 须转义 LIKE 通配符：_ 与 % 不被当通配。"""
        us = create_unit(self.org, '研发_部')
        create_unit(self.org, '研发X部')  # 兄弟：不匹配 /研发_部 前缀
        pct = create_unit(self.org, '交付%组')
        ids = subtree_unit_ids(self.org.pk, ['/研发_部'])
        self.assertIn(us.pk, ids)
        self.assertNotIn(self.root.pk, ids)
        ids_pct = subtree_unit_ids(self.org.pk, [pct.path])
        self.assertEqual(ids_pct, {pct.pk})

    def test_other_org_subtree_not_matched(self) -> None:
        other_org = OrganizationFactory()
        other_unit = create_unit(other_org, '交付部')
        self.assertEqual(subtree_unit_ids(self.org.pk, ['/交付部']), {self.root.pk, self.one.pk, self.two.pk})
        self.assertNotIn(other_unit.pk, subtree_unit_ids(self.org.pk, ['/交付部']))


class UnitProjectAccessTests(TestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.root, self.one, self.two = _tree(self.org)
        self.project = ProjectFactory(organization=self.org)
        IamUnitProjectLink.objects.create(unit=self.one, project=self.project)

    def _join(self, unit, source='manual'):
        user = UserFactory()
        IamUnitMember.objects.create(unit=unit, user=user, source=source)
        return user

    def test_own_unit_member_sees_linked_project(self) -> None:
        user = self._join(self.one)
        self.assertEqual(project_ids_for_user_via_units(user, self.org.pk), {self.project.pk})
        self.assertTrue(user_has_unit_access(user, self.project))

    def test_parent_unit_member_inherits_access(self) -> None:
        user = self._join(self.root)
        self.assertEqual(project_ids_for_user_via_units(user, self.org.pk), {self.project.pk})
        self.assertTrue(user_has_unit_access(user, self.project))

    def test_sibling_unit_member_does_not_see(self) -> None:
        user = self._join(self.two)
        self.assertEqual(project_ids_for_user_via_units(user, self.org.pk), set())
        self.assertFalse(user_has_unit_access(user, self.project))

    def test_user_without_units_sees_nothing(self) -> None:
        user = UserFactory()
        self.assertEqual(project_ids_for_user_via_units(user, self.org.pk), set())
        self.assertFalse(user_has_unit_access(user, self.project))

    def test_cross_org_project_not_visible(self) -> None:
        """判定以 project.organization 限定，他组织的同名挂载不串门。"""
        other_org = OrganizationFactory()
        other_root = create_unit(other_org, '交付部')
        other_one = create_unit(other_org, '一科', parent=other_root)
        other_project = ProjectFactory(organization=other_org)
        IamUnitProjectLink.objects.create(unit=other_one, project=other_project)
        user = self._join(other_root)
        self.assertEqual(project_ids_for_user_via_units(user, other_org.pk), {other_project.pk})
        self.assertEqual(project_ids_for_user_via_units(user, self.org.pk), set())
        # 本组织用户对他组织项目：组织门已在外层把关，此处仅验证谓词不越 org 撞库
        self.assertEqual(project_ids_for_user_via_units(self._join(self.root), self.org.pk), {self.project.pk})
