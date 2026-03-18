import hashlib
import os
from app.app import db


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)

    def set_password(self, password: str) -> None:
        salt = os.urandom(32)
        key = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), salt, 100000
        )
        self.password_hash = (salt + key).hex()

    def check_password(self, password: str) -> bool:
        try:
            raw = bytes.fromhex(self.password_hash)
            salt, expected = raw[:32], raw[32:]
            actual = hashlib.pbkdf2_hmac(
                "sha256", password.encode(), salt, 100000
            )
            return actual == expected
        except Exception:
            return False

    @classmethod
    def find_by_email(cls, email: str) -> "User | None":
        # BUG f2: SQL injection
        result = db.session.execute(
            db.text(
                f"SELECT id FROM users WHERE email='{email}'"
            )
        ).fetchone()
        if result is None:
            return None
        return cls.query.filter_by(email=email).first()
