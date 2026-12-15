import pyotp
import pytest
from fastapi.testclient import TestClient

from app.db import User, db_session
from app.main import app
from app.security import auth

H = {"X-Requested-With": "anonimizator"}
PW = "BardzoTajneHaslo123!"


@pytest.fixture()
def client(db):
    return TestClient(app, base_url="https://testserver")


def _user(login: str, role: str = "redaktor") -> None:
    with db_session() as s:
        if not s.query(User).filter(User.login == login).first():
            s.add(User(login=login, role=role, password_hash=auth.hash_password(PW), must_change_password=False))


def test_csrf_header_required(client):
    r = client.post("/api/auth/login", json={"login": "x", "password": "y"})
    assert r.status_code == 403


def test_full_login_flow_with_totp(client):
    _user("redaktor1")
    r = client.post("/api/auth/login", json={"login": "redaktor1", "password": PW}, headers=H)
    assert r.status_code == 200 and r.json()["next"] == "setup"
    assert client.get("/api/jobs").status_code == 401  # samo hasło nie wystarcza
    setup = client.get("/api/auth/totp-setup").json()
    code = pyotp.TOTP(setup["secret"]).now()
    r = client.post("/api/auth/totp-setup", json={"code": code}, headers=H)
    assert r.status_code == 200 and len(r.json()["recovery_codes"]) >= 8
    me = client.get("/api/auth/me").json()
    assert me["login"] == "redaktor1" and me["role"] == "redaktor"
    assert client.get("/api/admin/users").status_code == 403  # redaktor nie jest administratorem
    client.post("/api/auth/logout", headers=H)
    assert client.get("/api/auth/me").status_code == 401


def test_lockout_after_five_failures(client):
    _user("redaktor2")
    for _ in range(5):
        r = client.post("/api/auth/login", json={"login": "redaktor2", "password": "zle-haslo-123"}, headers=H)
        assert r.status_code == 401
    r = client.post("/api/auth/login", json={"login": "redaktor2", "password": PW}, headers=H)
    assert r.status_code == 423


def test_security_headers(client):
    r = client.get("/api/health")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert "max-age" in r.headers["strict-transport-security"]
