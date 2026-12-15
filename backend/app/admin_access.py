from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from .config import get_settings


def is_admin_path(path: str) -> bool:
    return any(path == prefix or path.startswith(prefix + "/") for prefix in ("/api/admin", "/api/admin-auth"))


def is_admin_host(request: Request) -> bool:
    origin = get_settings().admin_origin
    if not origin:
        return False
    try:
        actual = urlsplit("//" + request.headers.get("host", ""))
        expected = urlsplit(origin)
        return (actual.hostname == expected.hostname and (actual.port or 443) == (expected.port or 443)
                and actual.username is None and actual.password is None)
    except ValueError:
        return False


def require_admin_host(request: Request) -> None:
    if get_settings().admin_origin and not is_admin_host(request):
        raise HTTPException(404, "not found")


def request_origin(request: Request) -> str:
    return get_settings().admin_origin if is_admin_host(request) else get_settings().frontend_origin
