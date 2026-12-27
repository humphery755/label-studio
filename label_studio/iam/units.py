"""部门树的路径维护与子树判定（Spec §5.1/§6）。

模型 import 一律函数体内（iam 模块纪律）。
"""

from typing import TYPE_CHECKING

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

if TYPE_CHECKING:
    from organizations.models import Organization
    from projects.models import Project
    from users.models import User

    from iam.models import IamOrgUnit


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
        IamOrgUnit.objects.filter(pk=pk).update(path=new_path + path[len(old_path):])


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
    """空树守卫：有子部门/成员/项目挂载时拒绝删除（M2 追加组与 claim 绑定守卫）。"""
    if unit.children.exists():
        raise ValidationError('部门下仍有子部门，不能删除')
    if unit.iam_members.exists():
        raise ValidationError('部门下仍有成员，不能删除')
    if unit.project_links.exists():
        raise ValidationError('部门仍挂载着项目，不能删除')
    unit.delete()
