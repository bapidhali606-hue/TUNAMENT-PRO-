import io
import os
import pytest

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["SECRET_KEY"] = "test-secret"

from app import app, db
from models import Wallet, WalletTransaction

TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001"
    "0000000108060000001f15c4890000000d494441"
    "54789c63f8cfc0000003010100c9fe92ef0000000049454e44ae426082"
)


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        with app.app_context():
            db.create_all()
        yield c


def get_csrf(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    marker = 'name="csrf-token" content="'
    idx = html.index(marker) + len(marker)
    return html[idx:html.index('"', idx)]


def test_account_avatar_wallet_add_balance_and_admin_credit(client):
    r_set = client.get("/settings")
    assert r_set.status_code in (302, 401)

    csrf = get_csrf(client, "/register")
    r = client.post("/api/register", json={
        "full_name": "Cyber Player", "email": "cyber@zxomff.com", "password": "Password123",
        "game_name": "ZX_Cyber", "game_uid": "11223344", "mobile_number": "9000000000"
    }, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200

    acct_html = client.get("/profile").get_data(as_text=True)
    assert "ACCOUNT" in acct_html and "WALLET" in acct_html and "ZX-ACC-" in acct_html and "Change Password" in acct_html

    av = client.post("/api/profile/avatar", data={"avatar": (io.BytesIO(TINY_PNG), "me.png")},
                     headers={"X-CSRF-Token": csrf}, content_type="multipart/form-data")
    assert av.status_code == 200 and av.get_json()["avatar_url"].startswith("/static/uploads/avatars/")

    w_html = client.get("/wallet").get_data(as_text=True)
    assert "ADD BALANCE" in w_html

    ab_html = client.get("/add-balance").get_data(as_text=True)
    assert "Available Free Reward Offers" in ab_html

    csrf = get_csrf(client, "/add-balance")
    ok1 = client.post("/api/rewards/1/claim", json={}, headers={"X-CSRF-Token": csrf})
    assert ok1.status_code == 200 and ok1.get_json()["balance"] == 100
    dup1 = client.post("/api/rewards/1/claim", json={}, headers={"X-CSRF-Token": csrf})
    assert dup1.status_code == 409

    a_csrf = get_csrf(client, "/admin/login")
    client.post("/admin/login", data={
        "csrf_token": a_csrf, "email": "admin@zxomff.com", "password": "ChangeMe@12345"
    }, follow_redirects=True)
    assert client.post("/api/admin/wallet/adjust", json={"user_id": 1, "amount": 0}, headers={"X-CSRF-Token": a_csrf}).status_code == 400
    assert client.post("/api/admin/wallet/adjust", json={"user_id": 1, "amount": 75, "description": "Event Bonus"}, headers={"X-CSRF-Token": a_csrf}).status_code == 200
    assert client.post("/api/admin/wallet/adjust", json={"user_id": 1, "amount": -99999, "description": "Overdraw"}, headers={"X-CSRF-Token": a_csrf}).status_code == 400

    with app.app_context():
        assert Wallet.query.filter_by(user_id=1).first().balance == 175
        assert WalletTransaction.query.filter_by(user_id=1).count() >= 3
