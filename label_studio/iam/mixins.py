"""对象级权限 mixin：项目成员资格、标注员 own-work 与用户资料可见性。"""

from typing import TYPE_CHECKING

from iam.config import enforcement_enabled
from iam.roles import has_active_membership, is_org_admin
from tasks.mixins import AnnotationMixin as UpstreamAnnotationMixin

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser
    from projects.models import Project
    from users.models import User


class AnnotationMixin(UpstreamAnnotationMixin):
    """标注对象权限：非管理角色只能读写自己完成的标注。"""

    def has_permission(self, user: 'User | AnonymousUser') -> bool:
        if not enforcement_enabled():
            return super().has_permission(user)
        if not type(self).restricted_to_own_work(user, self.project):
            return True
        return self.completed_by_id == user.id

    @classmethod
    def restricted_to_own_work(cls, user: 'User | AnonymousUser', project: 'Project') -> bool:
        if not enforcement_enabled():
            return False
        return not (user.is_superuser or is_org_admin(user, project.organization_id))


# projects.mixins 顶层 import projects.functions.utils，后者又 import tasks.models；
# 加载 tasks.models 读 ANNOTATION_MIXIN 时会回到本模块，因此 AnnotationMixin 必须先定义，
# 再导入另外两个上游 mixin 模块。
from projects.mixins import ProjectMixin as UpstreamProjectMixin  # noqa: E402
from users.mixins import UserMixin as UpstreamUserMixin  # noqa: E402


class ProjectMixin(UpstreamProjectMixin):
    """项目对象权限：以项目所属组织的活动成员资格为准。"""

    def has_permission(self, user: 'User | AnonymousUser') -> bool:
        if not enforcement_enabled():
            return super().has_permission(user)
        from projects.models import ProjectMember  # 模型 import 延后，避免应用加载阶段的循环依赖

        user.project = self  # link for activity log
        if user.is_superuser:
            return True
        # [iam] 定制点：部门继承嵌在活动成员资格子句内（Spec §6）——放外层会让被停用用户
        # 凭陈旧部门行保访问（授权洞）
        from iam.units import user_has_unit_access

        from projects.models import ProjectMember  # 模型 import 延后，避免应用加载阶段的循环依赖

        return has_active_membership(user, self.organization_id) and (
            is_org_admin(user, self.organization_id)
            or ProjectMember.objects.filter(user=user, project=self, enabled=True).exists()
            or user_has_unit_access(user, self)
        )


class UserMixin(UpstreamUserMixin):
    """用户资料权限：本人或目标用户活动组织的管理员。"""

    def has_permission(self, user: 'User | AnonymousUser') -> bool:
        if not enforcement_enabled():
            return super().has_permission(user)
        return self.pk == user.pk or is_org_admin(user, self.active_organization_id)
