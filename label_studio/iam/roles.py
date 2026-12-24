"""组织成员角色枚举。

本模块禁止在顶层 import 任何模型：organizations/models.py 与 projects/models.py 会经 settings 钩子反向加载 iam，
模型 import 只能写在函数体内。
"""

from django.db import models


class Role(models.TextChoices):
    ADMIN = 'admin', 'Administrator'
    ANNOTATOR = 'annotator', 'Annotator'


class RoleSource(models.TextChoices):
    MANUAL = 'manual', 'Manual'
    OIDC = 'oidc', 'OIDC'
    SAML = 'saml', 'SAML'
    SCIM = 'scim', 'SCIM'
    API = 'api', 'API'
