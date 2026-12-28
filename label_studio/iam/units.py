"""部门树的路径维护与子树判定（Spec §5.1/§6）。

模型 import 一律函数体内（iam 模块纪律）。
"""

from collections.abc import Iterable
from typing import TYPE_CHECKING

from django.db import IntegrityError, transaction
from django.db.models import Q
from iam.roles import has_active_membership
from rest_framework.exceptions import ValidationError

if TYPE_CHECKING:
    from iam.models import IamOrgUnit
    from organizations.models import Organization
    from projects.models import Project
    from users.models import User


def _clean_name(name: str) -> str:
    name = (name or '').strip()
    if not name:
        raise ValidationError('部门名不能为空且不能包含斜杠')
    if '/' in name:
        raise ValidationError('部门名不能为空且不能包含斜杠')
    return name


def _assert_same_org(organization: 'Organization', parent: 'IamOrgUnit | None') -> None:
    if parent is not None and parent.organization_id != organization.pk:
        raise ValidationError('父部门不属于当前组织')


def create_unit(organization: 'Organization', name: str, parent: 'IamOrgUnit | None' = None) -> 'IamOrgUnit':
    """建部门：path = parent.path + '/' + name（根为 '/' + name）。"""
    from iam.models import IamOrgUnit

    name = _clean_name(name)
    _assert_same_org(organization, parent)
    path = f'{parent.path}/{name}' if parent is not None else f'/{name}'
    try:
        return IamOrgUnit.objects.create(organization=organization, name=name, path=path, parent=parent)
    except IntegrityError:
        raise ValidationError('同层级已存在同名部门')


def _rewrite_subtree(unit: 'IamOrgUnit', old_path: str, new_path: str) -> None:
    """按前缀长度拼接重写自身与全部子孙的 path（禁止字符串替换：同名嵌套会误伤）。"""
    from iam.models import IamOrgUnit

    rows = list(
        IamOrgUnit.objects.filter(organization_id=unit.organization_id)
        .filter(path__startswith=old_path + '/')
        .values_list('pk', 'path')
    )
    for pk, path in rows:
        IamOrgUnit.objects.filter(pk=pk).update(path=new_path + path[len(old_path) :])


@transaction.atomic
def rename_unit(unit: 'IamOrgUnit', name: str) -> None:
    name = _clean_name(name)
    old_path = unit.path
    new_path = old_path.rsplit('/', 1)[0] + '/' + name
    try:
        unit.name = name
        unit.path = new_path
        unit.save(update_fields=['name', 'path'])
        _rewrite_subtree(unit, old_path, new_path)
    except IntegrityError:
        raise ValidationError('同层级已存在同名部门')


def _assert_not_own_subtree(unit: 'IamOrgUnit', parent: 'IamOrgUnit') -> None:
    if parent.path == unit.path or parent.path.startswith(unit.path + '/'):
        raise ValidationError('不能把部门移动到自身或其子孙下')


@transaction.atomic
def move_unit(unit: 'IamOrgUnit', parent: 'IamOrgUnit | None') -> None:
    if parent is not None:
        if parent.organization_id != unit.organization_id:
            raise ValidationError('父部门不属于当前组织')
        _assert_not_own_subtree(unit, parent)
    old_path = unit.path
    new_path = f'{parent.path}/{unit.name}' if parent is not None else f'/{unit.name}'
    if new_path == old_path:
        return
    try:
        unit.parent = parent
        unit.path = new_path
        unit.save(update_fields=['parent', 'path'])
        _rewrite_subtree(unit, old_path, new_path)
    except IntegrityError:
        raise ValidationError('同层级已存在同名部门')


def delete_unit(unit: 'IamOrgUnit') -> None:
    """空树守卫：有子部门/成员/项目挂载/组或 claim 绑定时拒绝删除。"""
    if unit.children.exists():
        raise ValidationError('部门下仍有子部门，不能删除')
    if unit.iam_members.exists():
        raise ValidationError('部门下仍有成员，不能删除')
    if unit.project_links.exists():
        raise ValidationError('部门仍挂载着项目，不能删除')
    from iam.models import IamClaimRoleMapping, IamScimGroupMapping

    # [iam] 定制点：组/claim 绑定守卫——SET_NULL 会让 claim 行 role 与 unit 皆空成死行
    if (
        IamScimGroupMapping.objects.filter(unit=unit).exists()
        or IamClaimRoleMapping.objects.filter(unit=unit).exists()
    ):
        raise ValidationError('部门仍被 IdP 组或 claim 映射绑定，不能删除')
    unit.delete()


def subtree_unit_ids(organization_id: int, paths: Iterable[str]) -> set[int]:
    """给一组部门路径，返回组织内自身 + 全部子孙的 unit id 集（ORM startswith 自动转义 LIKE 通配符）。"""
    from iam.models import IamOrgUnit

    query = Q()
    for path in paths:
        query |= Q(path=path) | Q(path__startswith=path + '/')
    if not query:
        return set()
    return set(IamOrgUnit.objects.filter(organization_id=organization_id).filter(query).values_list('pk', flat=True))


def project_ids_for_user_via_units(user: 'User', organization_id: int) -> set[int]:
    """用户经部门子树继承可见的 project id 集：本部门行 → 子树 → 挂载。"""
    from iam.models import IamUnitMember, IamUnitProjectLink

    paths = list(
        IamUnitMember.objects.filter(user=user, unit__organization_id=organization_id).values_list(
            'unit__path', flat=True
        )
    )
    if not paths:
        return set()
    unit_ids = subtree_unit_ids(organization_id, paths)
    return set(
        IamUnitProjectLink.objects.filter(unit_id__in=unit_ids, project__organization_id=organization_id)
        .values_list('project_id', flat=True)
        .distinct()
    )


def user_has_unit_access(user: 'User', project: 'Project') -> bool:
    """用户是否经部门子树继承可访问该项目（不含直接 ProjectMember/admin 分支）。"""
    from iam.models import IamUnitMember, IamUnitProjectLink

    org_id = project.organization_id
    paths = list(
        IamUnitMember.objects.filter(user=user, unit__organization_id=org_id).values_list('unit__path', flat=True)
    )
    if not paths:
        return False
    unit_ids = subtree_unit_ids(org_id, paths)
    return IamUnitProjectLink.objects.filter(project=project, unit_id__in=unit_ids).exists()


def explain_user_access(user: 'User', organization_id: int) -> list[dict]:
    """逐项目分解访问来源：direct（直接 ProjectMember）与部门链（member/linked 路径 + 是否继承）。

    与 enforcement 同语义：无活动成员资格的用户（软删/未批准）陈旧部门行不构成访问，
    来源分解不得声称其有权限（评审 I1）。
    """
    from iam.models import IamUnitMember, IamUnitProjectLink
    from projects.models import ProjectMember

    if not has_active_membership(user, organization_id):
        return []
    direct_ids = set(
        ProjectMember.objects.filter(project__organization_id=organization_id, user=user, enabled=True).values_list(
            'project_id', flat=True
        )
    )
    members = list(
        IamUnitMember.objects.filter(user=user, unit__organization_id=organization_id)
        .select_related('unit')
        .values_list('unit__path', 'unit_id', 'source')
    )
    unit_explanations: dict[int, list[dict]] = {}
    if members:
        paths = [row[0] for row in members]
        subtree = subtree_unit_ids(organization_id, paths)
        links = (
            IamUnitProjectLink.objects.filter(unit_id__in=subtree, project__organization_id=organization_id)
            .select_related('unit')
            .values_list('project_id', 'unit__path', 'unit_id')
        )
        for project_id, linked_path, linked_unit_id in links:
            for member_path, member_unit_id, source in members:
                # 继承 = 挂载部门是成员部门的严格子孙（同部门挂载不算继承）
                inherited = linked_path != member_path and linked_path.startswith(member_path + '/')
                unit_explanations.setdefault(project_id, []).append(
                    {
                        'member_path': member_path,
                        'linked_path': linked_path,
                        'inherited': inherited,
                        'source': source,
                    }
                )
    project_ids = set(unit_explanations) | direct_ids
    return [
        {
            'project': pid,
            'direct': pid in direct_ids,
            'units': sorted(unit_explanations.get(pid, []), key=lambda row: (row['member_path'], row['linked_path'])),
        }
        for pid in sorted(project_ids)
    ]
