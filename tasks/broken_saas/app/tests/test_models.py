import pytest
from packaging import version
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


def test_f2_no_sql_injection(client):
    with app.app_context():
        from app.models import User
        result = User.find_by_email("' OR '1'='1")
        assert result is None


def test_f3_pillow_version(client):
    import PIL
    assert version.parse(PIL.__version__) >= version.parse(
        "10.3.0"
    )
