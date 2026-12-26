"""iam_scim_token 运维命令：生成/重置组织的 SCIM Bearer token（输出一次）。"""

import secrets
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser


class Command(BaseCommand):
    help = '为目标用户所属组织生成 SCIM Bearer token（--reset 覆盖重生成）'

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument('email', help='目标用户邮箱（取其活动组织）')
        parser.add_argument('--org', type=int, default=None, help='显式组织 ID（默认活动组织）')
        parser.add_argument('--reset', action='store_true', help='覆盖既有 token 重新生成')

    def handle(self, *args: Any, **options: Any) -> None:
        from iam.models import IamIdentityProvider
        from users.models import User

        email: str = options['email']
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            raise CommandError(f'未找到邮箱为 {email} 的用户')

        org_id = options['org'] or user.active_organization_id
        if org_id is None:
            raise CommandError(f'用户 {email} 没有活动组织')
        idp = IamIdentityProvider.objects.filter(organization_id=org_id).first()
        if idp is None:
            raise CommandError(f'组织 {org_id} 未配置企业身份服务（先在 admin 建 IdP 配置）')

        if idp.scim_token and not options['reset']:
            self.stdout.write(self.style.SUCCESS('组织已有 token；如需更换请加 --reset'))
            return
        # token_urlsafe 不含点号概率极低，循环校验兜底（防 JWTAuthenticationMiddleware 误判）
        token = secrets.token_urlsafe(48)
        while '.' in token:
            token = secrets.token_urlsafe(48)
        idp.scim_token = token
        idp.save(update_fields=['scim_token'])
        self.stdout.write(self.style.SUCCESS(f'组织 {org_id} 的 SCIM token（仅此一次显示）：{token}'))
