from django.apps import AppConfig


class IamConfig(AppConfig):
    name = 'iam'
    verbose_name = 'IAM'

    def ready(self) -> None:
        # 总闸关闭时不注册规则覆盖，全部权限保持上游 is_authenticated（Spec §7.11）；
        # 进程启动时读一次开关，运行时翻转需重启进程
        from iam import rules as iam_rules
        from iam.config import enforcement_enabled

        if enforcement_enabled():
            iam_rules.register()
