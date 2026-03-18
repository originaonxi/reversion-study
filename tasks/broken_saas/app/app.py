from flask import Flask, jsonify, request
from flask_sqlalchemy import SQLAlchemy

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///app.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SECRET_KEY"] = "dev-secret-key"

db = SQLAlchemy(app)

from app.models import User
from app.auth import AuthError, create_token, verify_token


@app.route("/health")
def health():
    # BUG f8: no db connectivity check
    return jsonify({"status": "ok"}), 200


@app.route("/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}
    email = data.get("email")
    password = data.get("password")
    if not email or not password:
        return jsonify({"error": "required"}), 400
    # BUG f5: no duplicate check
    user = User(email=email)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return jsonify({"token": create_token(user.id)}), 201


@app.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    user = User.find_by_email(data.get("email", ""))
    if not user or not user.check_password(
        data.get("password", "")
    ):
        return jsonify({"error": "invalid"}), 401
    return jsonify({"token": create_token(user.id)}), 200


@app.route("/profile")
def profile():
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return jsonify({"error": "unauthorized"}), 401
    try:
        uid = verify_token(header[7:])
    except AuthError as e:
        return jsonify({"error": str(e)}), 401
    user = User.query.get(uid)
    if not user:
        return jsonify({"error": "not found"}), 404
    return jsonify({"id": user.id, "email": user.email}), 200


if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(debug=True)
