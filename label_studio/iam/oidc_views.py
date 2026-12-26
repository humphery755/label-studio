"""OIDC 组织级登录视图（Spec §5.2）。

协议主体复用 mozilla-django-oidc 的 backend 方法与 state 工具；配置经实例注入
（IamOIDCBackend._config），不注册全局 AUTHENTICATION_BACKENDS。
模型 import 一律函数体内。
"""

import os
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from django.contrib.auth import login
from django.http import Http404, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import render
from django.views import View

from iam.oidc_discovery import DiscoveryError
from iam.oidc_provisioning import ProvisioningDenied, provision_oidc_user
from iam import oidc_discovery
from mozilla_django_oidc.auth import OIDCAuthenticationBackend
from mozilla_django_oidc.utils import (
    absolutify,
    add_state_and_verifier_and_nonce_to_session,
    base64_url_encode,
    generate_code_challenge,
)
from mozilla_django_oidc.views import get_next_url

if TYPE_CHECKING:
    from iam.models import IamIdentityProvider
    from users.models import User

_DENIED_TEXT = {
    'no_email': 'IdP 未返回邮箱地址，无法登录',
    'jit_disabled': '本组织未开放自动注册，请联系管理员添加你的账号',
    'discovery_failed': '无法连接企业身份服务，请稍后重试或联系管理员',
}


def _load_idp(org_pk: int) -> 'IamIdentityProvider':
    """按 URL org_pk 取组织与其 IdP 配置；任一缺失 404。"""
    from organizations.models import Organization

    organization = Organization.objects.filter(pk=org_pk).first()
    if organization is None:
        raise Http404('组织不存在')
    idp = getattr(organization, 'iam_idp', None)
    if idp is None:
        raise Http404('该组织未配置企业身份服务')
    return idp


def _state_org_pk(state: str) -> int | None:
    """解析 state 前缀 S2-<org_pk>-<random>；格式不符返回 None。"""
    if not state.startswith('S2-'):
        return None
    _, _, rest = state.partition('S2-')
    org_str, sep, _ = rest.partition('-')
    if not sep or not org_str.isdigit():
        return None
    return int(org_str)


class IamOIDCBackend(OIDCAuthenticationBackend):
    """per-org 配置的 OIDC backend：config dict 实例注入，miss 时回退全局 settings。"""

    def __init__(self, config: dict, *args, **kwargs) -> None:
        self._config = config
        super().__init__(*args, **kwargs)

    def get_settings(self, attr, *args):
        if attr in self._config:
            return self._config[attr]
        from django.conf import settings as django_settings

        return getattr(django_settings, attr, None)


def _backend_for(idp: 'IamIdentityProvider', endpoints: dict) -> IamOIDCBackend:
    from django.conf import settings as django_settings

    config = {
        'OIDC_OP_TOKEN_ENDPOINT': endpoints['token_endpoint'],
        'OIDC_OP_USER_ENDPOINT': endpoints['userinfo_endpoint'],
        'OIDC_OP_JWKS_ENDPOINT': endpoints['jwks_endpoint'],
        'OIDC_RP_CLIENT_ID': idp.client_id,
        'OIDC_RP_CLIENT_SECRET': idp.client_secret,
        'OIDC_RP_SIGN_ALGO': django_settings.OIDC_RP_SIGN_ALGO,
        'OIDC_USE_NONCE': True,
    }
    return IamOIDCBackend(config)


class IamOidcLoginView(View):
    """发起 OIDC 授权码流程：302 到 IdP，state 编入 org_pk。"""

    def get(self, request, org_pk: int):
        idp = _load_idp(org_pk)
        try:
            endpoints = oidc_discovery.get_endpoints(idp)
        except DiscoveryError:
            return render(request, 'iam/oidc_denied.html', {'code': 'discovery_failed'}, status=502)

        code_verifier = base64_url_encode(os.urandom(32))
        state = f'S2-{org_pk}-{base64_url_encode(os.urandom(16))}'
        nonce = base64_url_encode(os.urandom(16))
        redirect_uri = absolutify(request, f'/oidc/{org_pk}/callback/')

        params = {
            'client_id': idp.client_id,
            'response_type': 'code',
            'scope': idp.scopes,
            'redirect_uri': redirect_uri,
            'state': state,
            'nonce': nonce,
        }
        if idp.use_pkce:
            params['code_challenge'] = generate_code_challenge(code_verifier, 'S256')
            params['code_challenge_method'] = 'S256'

        add_state_and_verifier_and_nonce_to_session(request, state, params, code_verifier)
        return HttpResponseRedirect(f'{endpoints["authorization_endpoint"]}?{urlencode(params)}')


class IamOidcCallbackView(View):
    """IdP 回调：校验 state（含 org 绑定）→ 换 token → JIT 供给 → 登录。"""

    def get(self, request, org_pk: int):
        state = request.GET.get('state')
        code = request.GET.get('code')
        if not state or not code:
            return HttpResponseBadRequest('缺少 state 或 code')

        session_states = request.session.get('oidc_states', {})
        entry = session_states.get(state)
        if entry is None:
            return HttpResponseBadRequest('state 无效或已过期')
        if _state_org_pk(state) != org_pk:
            return HttpResponseBadRequest('state 与组织不匹配')

        idp = _load_idp(org_pk)
        try:
            endpoints = oidc_discovery.get_endpoints(idp)
        except DiscoveryError:
            return render(request, 'iam/oidc_denied.html', {'code': 'discovery_failed'}, status=502)

        nonce = entry.get('nonce')
        code_verifier = entry.get('code_verifier')
        del request.session['oidc_states'][state]

        backend = _backend_for(idp, endpoints)
        token_payload = {
            'client_id': idp.client_id,
            'client_secret': idp.client_secret,
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': absolutify(request, f'/oidc/{org_pk}/callback/'),
        }
        if code_verifier is not None:
            token_payload['code_verifier'] = code_verifier

        token_info = backend.get_token(token_payload)
        id_token = token_info.get('id_token')
        access_token = token_info.get('access_token')
        payload = backend.verify_token(id_token, nonce=nonce)
        userinfo = backend.get_userinfo(access_token, id_token, payload)

        try:
            user, _created = provision_oidc_user(userinfo, idp)
        except ProvisioningDenied as exc:
            return render(request, 'iam/oidc_denied.html', {'code': exc.reason}, status=403)

        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        next_url = get_next_url(request, 'next') or '/projects/'
        return HttpResponseRedirect(next_url)
