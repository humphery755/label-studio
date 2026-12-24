"""IAM 强制层总闸。"""

from django.conf import settings


def enforcement_enabled() -> bool:
    """False 时规则、对象级、准入门与中间件全部回退上游行为。"""
    return getattr(settings, 'IAM_ENFORCEMENT', True)
