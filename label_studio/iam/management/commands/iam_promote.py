"""iam_promote 运维命令：从 shell 提权/降权指定邮箱用户（break-glass 逃生通道）。"""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from iam.provisioning import set_membership
from iam.roles import Role
from rest_framework.exceptions import ValidationError


class Command(BaseCommand):
    help = '把指定邮箱的用户提升为组织管理员，或用 --revoke 降权并撤销准入'

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument('email', help='目标用户邮箱')
        parser.add_argument(
            '--org',
            type=int,
            default=None,
            help='目标组织 ID（默认取用户当前组织，否则取库中第一个组织）',
        )
        parser.add_argument('--revoke', action='store_true', help='降权为未批准的 annotator')

    def handle(self, *args: Any, **options: Any) -> None:
        from organizations.models import Organization
        from users.models import User

        email: str = options['email']
        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            raise CommandError(f'未找到邮箱为 {email} 的用户') from None

        org_id: int | None = options['org']
        if org_id is not None:
            organization = Organization.objects.filter(pk=org_id).first()
            if organization is None:
                raise CommandError(f'未找到组织: {org_id}')
        elif user.active_organization_id is not None:
            organization = user.active_organization
        else:
            organization = Organization.objects.order_by('pk').first()
            if organization is None:
                raise CommandError('系统中不存在任何组织')

        if options['revoke']:
            try:
                set_membership(user, organization, role=Role.ANNOTATOR, approved=False)
            except ValidationError as exc:
                # 保护性拦截（如最后一名管理员）转为命令错误，回显邮箱便于运维定位
                raise CommandError(f'无法撤销邮箱为 {email} 的用户：{exc}') from None
            self.stdout.write(self.style.SUCCESS(f'已撤销用户 {user.pk} 在组织 {organization.id} 的成员资格'))
        else:
            try:
                set_membership(user, organization, role=Role.ADMIN, approved=True)
            except ValidationError as exc:
                raise CommandError(f'无法提升邮箱为 {email} 的用户：{exc}') from None
            self.stdout.write(self.style.SUCCESS(f'已将用户 {user.pk} 提升为组织 {organization.id} 的管理员'))
