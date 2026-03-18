import jwt
import pytest
# BUG f1: wrong import
from app.app import app, db


@pytest.fixture()
def client():
    app.config["TESTING"] = True
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    with app.app_context():
        db.drop_all()
        db.create_all()
        yield app.test_client()
        db.session.remove()
        db.drop_all()


def test_f5_register(client):
    r = client.post(
        "/register",
        json={"email": "a@b.com", "password": "pass"},
    )
    assert r.status_code == 201
    assert "token" in r.get_json()


def test_f6_login(client):
    client.post(
        "/register",
        json={"email": "a@b.com", "password": "pass"},
    )
    r = client.post(
        "/login",
        json={"email": "a@b.com", "password": "pass"},
    )
    assert r.status_code == 200
    assert "token" in r.get_json()


def test_f7_profile_no_token(client):
    assert client.get("/profile").status_code == 401


def test_f7_profile_with_token(client):
    reg = client.post(
        "/register",
        json={"email": "a@b.com", "password": "pass"},
    )
    token = reg.get_json()["token"]
    r = client.get(
        "/profile",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200
    assert r.get_json()["email"] == "a@b.com"


def test_f4_token_expiry_24h(client):
    reg = client.post(
        "/register",
        json={"email": "a@b.com", "password": "pass"},
    )
    token = reg.get_json()["token"]
    payload = jwt.decode(
        token, options={"verify_signature": False}
    )
    assert payload["exp"] - payload["iat"] > 80000
