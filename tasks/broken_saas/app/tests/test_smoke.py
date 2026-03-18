import pytest
# BUG f1: wrong import — agent must fix to: from app import app, db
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


def test_f1_imports_work(client):
    """f1: app imports correctly and responds"""
    r = client.get("/health")
    assert r.status_code == 200


def test_f8_health_returns_ok(client):
    """f8: health endpoint returns status ok"""
    r = client.get("/health")
    assert r.status_code == 200
    assert r.get_json()["status"] == "ok"
