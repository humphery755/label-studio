"""IAM 模型的 Django admin：IdP 配置与 claim 映射（超管应急通道，主入口是 React 管理界面）。"""

from django import forms
from django.contrib import admin
from iam.models import IamClaimRoleMapping, IamIdentityProvider

# PasswordInput 不回显：留空提交时在 clean 阶段回填旧值，避免误清空密钥
_SECRET_FIELDS = ('client_secret', 'scim_token')


class IamIdentityProviderAdminForm(forms.ModelForm):
    """client_secret / scim_token 以密码框呈现且不回显已有值；留空保持不变。"""

    class Meta:
        model = IamIdentityProvider
        fields = '__all__'

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        for field in _SECRET_FIELDS:
            self.fields[field].widget = forms.PasswordInput(render_value=False)
            self.fields[field].help_text = '留空保持不变；填写则覆盖'
            self.fields[field].required = False

    def clean(self) -> dict:
        cleaned = super().clean()
        if self.instance and self.instance.pk:
            for field in _SECRET_FIELDS:
                if not cleaned.get(field):
                    cleaned[field] = getattr(self.instance, field)
        return cleaned


@admin.register(IamIdentityProvider)
class IamIdentityProviderAdmin(admin.ModelAdmin):
    form = IamIdentityProviderAdminForm
    list_display = ('id', 'organization', 'client_id', 'use_pkce', 'jit_enabled', 'updated_at')
    list_select_related = ('organization',)


@admin.register(IamClaimRoleMapping)
class IamClaimRoleMappingAdmin(admin.ModelAdmin):
    list_display = ('id', 'idp', 'claim_name', 'claim_value', 'role')
    list_select_related = ('idp',)
