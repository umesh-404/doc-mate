"""Role x action matrix, checked against every registered route.

Each ``APIRoute`` in the app must either be public (``authz.PUBLIC_PATHS``),
self-service (any signed-in user), or carry a ``require_action`` /
``require_role`` guard. Every guarded route is then called once per role and
must answer 403 ``insufficient_role`` exactly for the roles the policy denies.
"""

from __future__ import annotations

import re
import uuid

import pytest
from fastapi.routing import APIRoute

from app.core import authz
from app.main import app
from tests.conftest import bearer_for

ROLES = ("reception", "doctor", "admin")

#: Routes that legitimately return 5xx in tests (no object store / LLM).
_MAY_FAIL_UPSTREAM: frozenset[str] = frozenset()


def _guards(dependant) -> list:
    found = []
    for dep in dependant.dependencies:
        call = dep.call
        if hasattr(call, "allowed_roles"):
            found.append(call)
        found.extend(_guards(dep))
    return found


def _iter_api_routes():
    """Every APIRoute with its effective path, across included routers.

    FastAPI >= 0.16x keeps included routers as nested route groups; its
    public ``iter_route_contexts`` flattens them. Older versions list
    APIRoutes directly.
    """
    try:
        from fastapi.routing import iter_route_contexts
    except ImportError:  # pragma: no cover - older FastAPI
        for route in app.routes:
            if isinstance(route, APIRoute):
                yield route.path, route
        return
    for ctx in iter_route_contexts(app.routes):
        original = ctx.original_route
        if isinstance(original, APIRoute):
            yield (ctx.path or original.path), original


def _routes() -> list[tuple[str, str, APIRoute]]:
    out = []
    for path, route in _iter_api_routes():
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            out.append((method, path, route))
    assert len(out) > 40, "route discovery found too few routes"
    return out


ROUTES = _routes()
GUARDED = [
    (m, p, r)
    for (m, p, r) in ROUTES
    if p not in authz.PUBLIC_PATHS and p not in authz.SELF_SERVICE_PATHS
]


def _url(path: str) -> str:
    url = re.sub(r"\{[^}]+\}", lambda _: str(uuid.uuid4()), path)
    if path == "/documents":
        url += f"?patient_id={uuid.uuid4()}"
    if path == "/abha/lookup":
        url += "?abha_id=12345678901234"
    if path == "/coding/search":
        url += "?term=diabetes"
    if path == "/surveillance/trends":
        url += "?condition=diabetes"
    return url


@pytest.mark.parametrize("method,path,route", ROUTES, ids=[f"{m} {p}" for m, p, _ in ROUTES])
def test_every_route_is_classified(method, path, route):
    guards = _guards(route.dependant)
    if path in authz.PUBLIC_PATHS:
        assert not guards, f"{method} {path} is public but carries a role guard"
        return
    if path in authz.SELF_SERVICE_PATHS:
        return
    assert guards, f"{method} {path} has no require_action/require_role guard"
    actions = {getattr(g, "action", None) for g in guards} - {None}
    for action in actions:
        assert action in authz.POLICY


@pytest.fixture()
def role_users(make_user):
    return {
        "reception": make_user("reception"),
        "doctor": make_user("doctor"),
        # Admins must have MFA enrolled to get past setup mode.
        "admin": make_user("admin", mfa_enabled=True),
    }


@pytest.mark.parametrize("method,path,route", GUARDED, ids=[f"{m} {p}" for m, p, _ in GUARDED])
def test_route_enforces_the_role_matrix(client, role_users, method, path, route):
    guards = _guards(route.dependant)
    allowed = set.intersection(*(set(g.allowed_roles) for g in guards))
    url = _url(path)

    # Unauthenticated is always 401.
    client.cookies.clear()
    anon = client.request(method, url, json={})
    assert anon.status_code == 401, f"anonymous {method} {path} -> {anon.status_code}"

    for role in ROLES:
        resp = client.request(method, url, json={}, headers=bearer_for(role_users[role]))
        body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else None
        detail = body.get("detail") if isinstance(body, dict) else None
        denied = resp.status_code == 403 and isinstance(detail, dict) and detail.get("code") == "insufficient_role"
        if role in allowed:
            assert not denied, f"{role} should be allowed {method} {path}"
            # An allowed call must be handled cleanly (404/422/...), never crash.
            assert resp.status_code < 500 or path in _MAY_FAIL_UPSTREAM, (
                f"{role} {method} {path} -> {resp.status_code} {resp.text[:200]}"
            )
            assert resp.status_code != 401
        else:
            assert denied, f"{role} must be denied {method} {path} (got {resp.status_code} {resp.text[:200]})"


def test_matrix_key_decisions():
    p = authz.POLICY
    # Reception may not record consent, read consult notes, or export FHIR.
    for action in ("consent.grant", "consult.read", "consult.capture", "fhir.export"):
        assert "reception" not in p[action], action
    # ...but may take a withdrawal: as easy as giving (DPDP Act s.6(4)).
    assert "reception" in p["consent.revoke"]
    # Data-principal requests: the desk logs them, only the grievance officer
    # (admin) decides them; doctors are not part of the workflow.
    assert p["data_request.process"] == {"admin"}
    assert "doctor" not in p["data_request.create"]
    for action in ("retention.run", "incident.manage", "incident.read"):
        assert p[action] == {"admin"}, action
    # Admin is not a clinical role: no patient content.
    for action in ("patient.read", "patient.list", "document.read", "summary.read", "fhir.export", "abha.lookup", "consult.read"):
        assert "admin" not in p[action], action
    # Account management and the chain check are admin only.
    assert p["admin.users"] == {"admin"} and p["audit.verify"] == {"admin"}


def test_matrix_is_documented():
    import pathlib

    doc = pathlib.Path(__file__).resolve().parents[2] / "docs" / "api" / "auth-admin.md"
    text = doc.read_text(encoding="utf-8")
    for action in authz.POLICY:
        assert f"`{action}`" in text, f"{action} missing from docs/api/auth-admin.md"


def test_unknown_action_fails_loudly():
    with pytest.raises(KeyError):
        authz.roles_for("patient.delete_everything")


def test_scoping_hook_is_called(client, role_users, monkeypatch):
    """backend-platform's app.core.scoping.assert_patient_access is the single hook."""
    import types

    from fastapi import HTTPException

    calls = []

    def assert_patient_access(db, user, patient_id, *, action):
        calls.append((user.id, patient_id, action))
        raise HTTPException(status_code=404, detail="Patient not found")

    fake = types.SimpleNamespace(assert_patient_access=assert_patient_access)
    monkeypatch.setattr(authz, "_scoping_module", lambda: fake)
    pid = uuid.uuid4()
    resp = client.get(f"/patients/{pid}", headers=bearer_for(role_users["doctor"]))
    assert resp.status_code == 404
    assert calls == [(role_users["doctor"].id, pid, "patient.read")]
