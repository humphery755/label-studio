"""units.py 路径维护：建/改名/移动/删除与守卫（Spec §5.1）。"""

from django.test import TestCase
from iam.units import create_unit, delete_unit, move_unit, rename_unit
from iam.models import IamOrgUnit, IamUnitMember
from organizations.tests.factories import OrganizationFactory
from rest_framework.exceptions import ValidationError
from users.tests.factories import UserFactory


class CreateUnitTests(TestCase):
    def test_root_and_child_paths(self) -> None:
        org = OrganizationFactory()
        root = create_unit(org, '交付部')
        child = create_unit(org, '一科', parent=root)
        grandchild = create_unit(org, '甲组', parent=child)
        self.assertEqual(root.path, '/交付部')
        self.assertEqual(root.parent, None)
        self.assertEqual(child.path, '/交付部/一科')
        self.assertEqual(grandchild.path, '/交付部/一科/甲组')

    def test_name_with_slash_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            create_unit(OrganizationFactory(), 'a/b')

    def test_empty_name_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            create_unit(OrganizationFactory(), '')

    def test_same_level_duplicate_name_rejected(self) -> None:
        org = OrganizationFactory()
        create_unit(org, '交付部')
        with self.assertRaises(ValidationError):
            create_unit(org, '交付部')

    def test_parent_from_other_org_rejected(self) -> None:
        org, other = OrganizationFactory(), OrganizationFactory()
        foreign = create_unit(other, '他组')
        with self.assertRaises(ValidationError):
            create_unit(org, '交付部', parent=foreign)


class RenameUnitTests(TestCase):
    def test_rename_rewrites_descendants(self) -> None:
        org = OrganizationFactory()
        root = create_unit(org, '交付部')
        child = create_unit(org, '一科', parent=root)
        create_unit(org, '甲组', parent=child)
        rename_unit(root, '交付部X')
        root.refresh_from_db()
        child.refresh_from_db()
        self.assertEqual(root.path, '/交付部X')
        self.assertEqual(child.path, '/交付部X/一科')
        self.assertEqual(IamOrgUnit.objects.get(name='甲组').path, '/交付部X/一科/甲组')

    def test_rename_does_not_touch_sibling_prefix_unit(self) -> None:
        """兄弟前缀部门（/a 与 /ab）不受 /a 改名误伤。"""
        org = OrganizationFactory()
        unit_a = create_unit(org, 'a')
        unit_ab = create_unit(org, 'ab')
        rename_unit(unit_a, 'ax')
        unit_ab.refresh_from_db()
        self.assertEqual(unit_ab.path, '/ab')
        self.assertEqual(IamOrgUnit.objects.get(pk=unit_a.pk).path, '/ax')

    def test_rename_to_same_level_taken_name_rejected(self) -> None:
        org = OrganizationFactory()
        create_unit(org, 'a')
        b = create_unit(org, 'b')
        with self.assertRaises(ValidationError):
            rename_unit(b, 'a')


class MoveUnitTests(TestCase):
    def test_move_rewrites_subtree(self) -> None:
        org = OrganizationFactory()
        root = create_unit(org, '交付部')
        child = create_unit(org, '一科', parent=root)
        grand = create_unit(org, '甲组', parent=child)
        other_root = create_unit(org, '研发部')
        move_unit(child, other_root)
        child.refresh_from_db()
        grand.refresh_from_db()
        self.assertEqual(child.path, '/研发部/一科')
        self.assertEqual(grand.path, '/研发部/一科/甲组')

    def test_move_to_root(self) -> None:
        org = OrganizationFactory()
        root = create_unit(org, '交付部')
        child = create_unit(org, '一科', parent=root)
        move_unit(child, None)
        child.refresh_from_db()
        self.assertEqual(child.path, '/一科')
        self.assertIsNone(child.parent)

    def test_move_into_own_subtree_rejected(self) -> None:
        org = OrganizationFactory()
        root = create_unit(org, '交付部')
        child = create_unit(org, '一科', parent=root)
        grand = create_unit(org, '甲组', parent=child)
        with self.assertRaises(ValidationError):
            move_unit(root, grand)
        with self.assertRaises(ValidationError):
            move_unit(root, child)

    def test_move_to_same_level_taken_name_rejected(self) -> None:
        """移动后的新路径与目标层级既有部门重名 → 400。"""
        org = OrganizationFactory()
        other = create_unit(org, '研发部')
        create_unit(org, '一科')  # 顶层已有 /一科
        child = create_unit(org, '一科', parent=other)  # /研发部/一科
        with self.assertRaises(ValidationError):
            move_unit(child, None)  # → /一科 撞顶层既有行

    def test_move_parent_from_other_org_rejected(self) -> None:
        org, other = OrganizationFactory(), OrganizationFactory()
        unit = create_unit(org, '一科')
        foreign = create_unit(other, '他组')
        with self.assertRaises(ValidationError):
            move_unit(unit, foreign)


class DeleteUnitTests(TestCase):
    def test_delete_empty_tree_ok(self) -> None:
        org = OrganizationFactory()
        unit = create_unit(org, '交付部')
        delete_unit(unit)
        self.assertFalse(IamOrgUnit.objects.filter(pk=unit.pk).exists())

    def test_delete_with_children_rejected(self) -> None:
        org = OrganizationFactory()
        root = create_unit(org, '交付部')
        create_unit(org, '一科', parent=root)
        with self.assertRaises(ValidationError):
            delete_unit(root)

    def test_delete_with_members_rejected(self) -> None:
        org = OrganizationFactory()
        unit = create_unit(org, '交付部')
        IamUnitMember.objects.create(unit=unit, user=UserFactory(), source='manual')
        with self.assertRaises(ValidationError):
            delete_unit(unit)
