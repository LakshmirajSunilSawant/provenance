"""Who is making a request.

Two modes, chosen with PROVENANCE_AUTH:

dev (default)
    `Authorization: Bearer <user-id>` or `X-User: <user-id>` picks a user from
    the directory. Anyone can claim to be anyone. Use it locally and for the
    public demo on synthetic data, never with real documents.

proxy
    A sign-in proxy in front of the app (oauth2-proxy, Pomerium, Cloudflare
    Access, an ingress with OIDC) authenticates the person and forwards their
    verified email in a header, X-Forwarded-Email by default
    (PROVENANCE_AUTH_HEADER). The app trusts that header only from the proxy:
    PROVENANCE_PROXY_SECRET (compared with X-Proxy-Secret, which the proxy
    injects) and/or PROVENANCE_PROXY_TRUSTED (comma-separated CIDRs of the
    proxy's addresses). At least one must be set, otherwise every request is
    refused: a header anyone can send is not authentication.

    The email is matched against the user directory (PROVENANCE_USER_DIRECTORY,
    a YAML or JSON list of {id, name, email, roles, groups, team}). Unknown
    emails are refused unless PROVENANCE_AUTO_PROVISION=1, which creates them
    as employees in the all-staff group.

PROVENANCE_DEV_AUTH=0 (the older switch) selects proxy mode when PROVENANCE_AUTH is unset.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import os
import re
from pathlib import Path

from .models import User


class AuthError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def mode() -> str:
    m = os.environ.get("PROVENANCE_AUTH", "").strip().lower()
    if m in ("dev", "proxy"):
        return m
    if m:
        raise AuthError(500, f"PROVENANCE_AUTH must be 'dev' or 'proxy', not '{m}'")
    return "proxy" if os.environ.get("PROVENANCE_DEV_AUTH", "1") == "0" else "dev"


def check_config() -> list[str]:
    """Problems that make proxy mode unsafe; empty when the configuration is usable."""
    if mode() != "proxy":
        return []
    out = []
    if not os.environ.get("PROVENANCE_PROXY_SECRET") and not os.environ.get("PROVENANCE_PROXY_TRUSTED"):
        out.append("proxy mode needs PROVENANCE_PROXY_SECRET or PROVENANCE_PROXY_TRUSTED; "
                   "without one, anyone who reaches the app port can claim any email")
    secret = os.environ.get("PROVENANCE_PROXY_SECRET", "")
    if secret and len(secret) < 24:
        out.append("PROVENANCE_PROXY_SECRET must be at least 24 characters")
    for cidr in _trusted_networks_raw():
        try:
            ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            out.append(f"PROVENANCE_PROXY_TRUSTED: '{cidr}' is not an address or network")
    return out


def _trusted_networks_raw() -> list[str]:
    return [x.strip() for x in os.environ.get("PROVENANCE_PROXY_TRUSTED", "").split(",") if x.strip()]


def _from_proxy(client_ip: str | None, secret_header: str | None) -> bool:
    secret = os.environ.get("PROVENANCE_PROXY_SECRET", "")
    if secret and not hmac.compare_digest((secret_header or "").encode(), secret.encode()):
        return False
    nets = _trusted_networks_raw()
    if nets:
        try:
            ip = ipaddress.ip_address(client_ip or "")
        except ValueError:
            return False
        if not any(ip in ipaddress.ip_network(n, strict=False) for n in nets):
            return False
    return bool(secret or nets)


def load_directory(path: str | os.PathLike) -> list[User]:
    """Read a user directory file: a list of {id, name, email, roles, groups, team}."""
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if p.suffix.lower() in (".yaml", ".yml"):
        import yaml
        rows = yaml.safe_load(text) or []
    else:
        rows = json.loads(text)
    if isinstance(rows, dict):
        rows = rows.get("users", [])
    users = []
    for r in rows:
        email = str(r.get("email", "")).strip().lower()
        uid = str(r.get("id") or _slug(email))
        if not uid:
            raise ValueError(f"directory entry without id or email: {r}")
        users.append(User(uid, str(r.get("name") or email or uid), list(r.get("groups") or ["all-staff"]),
                          list(r.get("roles") or ["employee"]), str(r.get("team", "")), email=email))
    return users


def _slug(email: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", email.lower()).strip("-")


def resolve(engine, *, authorization: str | None, x_user: str | None, client_ip: str | None,
            headers: dict[str, str], provision) -> User:
    """Return the requesting user or raise AuthError. `provision(user)` stores a new auto-provisioned user."""
    if mode() == "dev":
        uid = x_user
        if authorization and authorization.lower().startswith("bearer "):
            uid = authorization.split(" ", 1)[1].strip()
        if not uid or uid not in engine.users:
            raise AuthError(401, "unknown user; send Authorization: Bearer <user-id>")
        return engine.users[uid]

    problems = check_config()
    if problems:
        raise AuthError(500, "authentication is misconfigured: " + "; ".join(problems))
    if not _from_proxy(client_ip, headers.get("x-proxy-secret")):
        raise AuthError(401, "request did not come through the sign-in proxy")
    header = os.environ.get("PROVENANCE_AUTH_HEADER", "X-Forwarded-Email").lower()
    email = (headers.get(header) or "").strip().lower()
    if not email or "@" not in email:
        raise AuthError(401, f"the sign-in proxy sent no {header} header")
    for u in engine.users.values():
        if u.email and u.email == email:
            return u
    if os.environ.get("PROVENANCE_AUTO_PROVISION", "0") != "1":
        raise AuthError(403, f"{email} is not in the user directory; ask an admin to add you")
    user = User(_slug(email), email.split("@")[0], ["all-staff"], ["employee"], "", email=email)
    if user.id in engine.users:   # an id clash with a directory entry under another email
        raise AuthError(403, f"{email} maps to an existing user id; ask an admin to add you")
    provision(user)
    return user
