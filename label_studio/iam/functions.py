"""注册与组织创建的租户感知挂钩（settings.CREATE_ORGANIZATION / SAVE_USER 指向此处）。"""

from typing import TYPE_CHECKING

from django.shortcuts import redirect
from django.urls import reverse

from iam.provisioning import set_membership
from iam.roles import Role, RoleSource
from iam.tenancy import resolve_signup_organization

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse
    from organizations.models import Organization
    from users.models import User


def create_organization(
    title: str, created_by: 'User', legacy_api_tokens_enabled: bool = False, **kwargs
) -> 'Organization':
    """经上游逻辑创建组织，再把创建者成员提升为已批准管理员。"""
    from organizations.functions import create_organization as upstream_create_organization

    org = upstream_create_organization(
        title=title, created_by=created_by, legacy_api_tokens_enabled=legacy_api_tokens_enabled, **kwargs
    )
    set_membership(created_by, org, role=Role.ADMIN, source=RoleSource.MANUAL, approved=True)
    return org


def save_user(request: 'HttpRequest', next_page: str | None, user_form) -> 'HttpResponse':
    """保存注册用户并按其租户归属落成员资格（复用上游 users.functions.common.save_user 流程）。"""
    from organizations.models import Organization
    from users.functions import login

    org = resolve_signup_organization(request.GET.get('token'))
    user = user_form.save()
    user.username = user.email.split('@')[0]
    user.save()

    if org is None:
        org = Organization.create_organization(created_by=user, title='Label Studio')
    else:
        set_membership(user, org, role=Role.ANNOTATOR, approved=False)
    user.active_organization = org
    user.save(update_fields=['active_organization'])

    request.advanced_json = {
        'email': user.email,
        'allow_newsletters': user.allow_newsletters,
        'update-notifications': 1,
        'new-user': 1,
        'how_find_us': user_form.cleaned_data.get('how_find_us', ''),
    }
    if user_form.cleaned_data.get('how_find_us', '') == 'Other':
        request.advanced_json['elaborate'] = user_form.cleaned_data.get('elaborate', '')

    redirect_url = next_page if next_page else reverse('projects:project-index')
    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    return redirect(redirect_url)
