"""OIDC discovery 抓取与解析（mozilla-django-oidc 无 discovery 能力，自实现，Spec §5.2）。

进程级 TTL 缓存：discovery 文档低频变化，缓存键为 IdP pk，异常不缓存直接上抛。
"""

import time
from typing import TYPE_CHECKING

import requests

if TYPE_CHECKING:
    from iam.models import IamIdentityProvider

_TTL_SECONDS = 3600
_REQUIRED_KEYS = ('authorization_endpoint', 'token_endpoint', 'userinfo_endpoint', 'jwks_uri')

# {idp_pk: (expires_at, endpoints)}
_CACHE: dict[int, tuple[float, dict]] = {}


class DiscoveryError(Exception):
    """discovery 抓取或解析失败（IdP 不可达 / 非 200 / 缺必需端点键）。"""


def get_endpoints(idp: 'IamIdentityProvider', force: bool = False) -> dict:
    """返回 IdP 的四端点 dict（jwks_uri 映射为 jwks_endpoint）；失败上抛 DiscoveryError。"""
    cached = _CACHE.get(idp.pk)
    if not force and cached is not None and cached[0] > time.time():
        return cached[1]
    try:
        response = requests.get(idp.discovery_url, timeout=10)
    except requests.RequestException as exc:
        raise DiscoveryError(f'无法访问 discovery 地址: {exc}') from exc
    if response.status_code != 200:
        raise DiscoveryError(f'discovery 响应非 200: {response.status_code}')
    try:
        document = response.json()
        if not isinstance(document, dict):
            raise ValueError(f'discovery 文档应为 JSON 对象，得到 {type(document).__name__}')
    except (ValueError, AttributeError) as exc:
        raise DiscoveryError(f'discovery 文档解析失败: {exc}') from exc
    missing = [key for key in _REQUIRED_KEYS if not document.get(key)]
    if missing:
        raise DiscoveryError(f'discovery 文档缺少必需键: {", ".join(missing)}')
    endpoints = {
        'authorization_endpoint': document['authorization_endpoint'],
        'token_endpoint': document['token_endpoint'],
        'userinfo_endpoint': document['userinfo_endpoint'],
        'jwks_endpoint': document['jwks_uri'],
    }
    _CACHE[idp.pk] = (time.time() + _TTL_SECONDS, endpoints)
    return endpoints
