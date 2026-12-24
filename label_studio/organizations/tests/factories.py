import factory
from core.utils.common import load_func
from django.conf import settings
from iam.roles import Role  # [iam] 定制点
from iam.tests.utils import set_member
from organizations.models import Organization


class OrganizationFactory(factory.django.DjangoModelFactory):
    title = factory.Faker('company')
    created_by = factory.SubFactory(load_func(settings.USER_FACTORY), active_organization=None)

    class Meta:
        model = Organization
        skip_postgeneration_save = True

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        return Organization.create_organization(**kwargs)

    @factory.post_generation
    def created_by_active_organization(self, create, extracted, **kwargs):
        if not create or not self.created_by:
            return
        self.created_by.active_organization = self
        self.created_by.save(update_fields=['active_organization'])

    @factory.post_generation
    def created_by_membership(self, create, extracted, **kwargs):
        if not create or not self.created_by:
            return
        # [iam] 定制点：测试用户保持历史全权语义
        set_member(self.created_by, self, role=Role.ADMIN)
