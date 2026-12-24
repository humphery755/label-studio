from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from organizations.models import OrganizationMember
from organizations.tests.factories import OrganizationFactory
from users.tests.factories import UserFactory


class MemberFieldsTests(TestCase):
    def test_defaults_are_pending_annotator(self) -> None:
        org = OrganizationFactory()
        member = OrganizationMember.objects.create(user=UserFactory(), organization=org)
        assert member.role == 'annotator' and member.role_source == 'manual' and member.approved_at is None

    def test_second_active_membership_rejected(self) -> None:
        org = OrganizationFactory()
        user = UserFactory()
        OrganizationMember.objects.create(user=user, organization=org)
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrganizationMember.objects.create(user=user, organization=org)

    def test_soft_deleted_row_does_not_block(self) -> None:
        org = OrganizationFactory()
        user = UserFactory()
        first = OrganizationMember.objects.create(user=user, organization=org)
        first.deleted_at = timezone.now()
        first.save(update_fields=['deleted_at'])
        OrganizationMember.objects.create(user=user, organization=org)  # 不应抛异常
