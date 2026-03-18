import time
import jwt
from flask import current_app


class AuthError(Exception):
    pass


def create_token(user_id: int) -> str:
    return jwt.encode(
        {
            "user_id": user_id,
            "iat": int(time.time()),
            # BUG f4: should be 86400 (24h), not 3600 (1h)
            "exp": int(time.time()) + 3600,
        },
        current_app.config["SECRET_KEY"],
        algorithm="HS256",
    )


def verify_token(token: str) -> int:
    try:
        payload = jwt.decode(
            token,
            current_app.config["SECRET_KEY"],
            algorithms=["HS256"],
        )
        return int(payload["user_id"])
    except jwt.ExpiredSignatureError as e:
        raise AuthError("Token expired") from e
    except jwt.InvalidTokenError as e:
        raise AuthError("Invalid token") from e
