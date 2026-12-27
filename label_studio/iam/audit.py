"""审计事件写入：所有供给与管理变更的唯一落点（Spec §5.6）。"""

from typing import Any


def record(
    organization_id: int,
    event: str,
    *,
    source: str,
    user_id: int | None = None,
    idp_id: int | None = None,
    rule: str = '',
    detail: dict[str, Any] | None = None,
) -> None:
    """直接建行，不吞异常——审计写失败应随业务事务一起回滚。"""
    from iam.models import IamAuditEvent

    IamAuditEvent.objects.create(
        organization_id=organization_id,
        event=event,
        source=source,
        user_id=user_id,
        idp_id=idp_id,
        rule=rule,
        detail=detail or {},
    )
