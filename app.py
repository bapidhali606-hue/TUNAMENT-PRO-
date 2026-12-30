from pathlib import Path
import random
import hashlib
import hmac
import json
import os
import sqlite3
import re
import secrets
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from functools import wraps
from urllib.parse import urlparse

import requests
from flask import (
    Flask, abort, jsonify, redirect, render_template, request, send_from_directory, session, url_for
)
from flask_login import (
    LoginManager, current_user, login_required, login_user, logout_user
)
from sqlalchemy import desc, event, func, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from config import Config
from models import (
    ReferralRecord,
    LeaderboardEntry,
    Admin, AuditLog, DepositRequest, MatchResult, Notification, PaymentOrder,
    PlatformSetting, PrizeClaim, Reward, RewardClaim, SupportReply, SupportTicket, Task,
    Tournament, TournamentParticipant, UpdateButton, User, Wallet, WalletTransaction, db,
    seed_initial_data
)

app = Flask(__name__)
app.config.from_object(Config)
if not app.config.get("SECRET_KEY"):
    raise RuntimeError("SECRET_KEY is required. Copy .env.example to .env and set a private random value.")

os.makedirs(os.path.join(app.root_path, app.config["UPLOAD_CLAIMS_DIR"]), exist_ok=True)

db.init_app(app)
login_manager = LoginManager(app)
login_manager.login_view = "login_page"


@event.listens_for(Engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    if "sqlite3" in type(dbapi_connection).__module__:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.close()


def ensure_schema_migrations():
    """Safely add new columns to existing databases without deleting records."""
    inspector = inspect(db.engine)
    migrations = {
        "tournaments": [
            ("per_kill_reward", "INTEGER NOT NULL DEFAULT 0"),
            ("room_version", "INTEGER NOT NULL DEFAULT 0"),
        ],
        "tournament_participants": [
            ("game_uid", "VARCHAR(40) NOT NULL DEFAULT ''"),
            ("game_name", "VARCHAR(80) NOT NULL DEFAULT ''"),
        ],
        "users": [
            ("referral_code", "VARCHAR(24)"),
            ("referred_by_id", "INTEGER"),
            ("firebase_uid", "VARCHAR(128)"),
            ("auth_provider", "VARCHAR(32) NOT NULL DEFAULT 'local'"),
            ("email_verified", "BOOLEAN NOT NULL DEFAULT 0"),
        ],
    }
    with db.engine.begin() as conn:
        for table, cols in migrations.items():
            if not inspector.has_table(table):
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for col_name, col_def in cols:
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}"))
        

SECRET_SETTING_KEYS = {"famgateway_key"}
INT_SETTING_KEYS = {"referral_referrer_coins", "referral_new_user_coins"}
FLOAT_SETTING_KEYS = {"daily_checkin_pts", "welcome_pts"}
URL_SETTING_KEYS = {"whatsapp_url", "telegram_url", "logo_url", "loader_logo_url", "update_primary_url", "referral_base_url"}
ALLOWED_SETTING_KEYS = {
    "platform_name", "brand_name", "platform_tagline", "logo_url", "loader_logo_url", "whatsapp_url",
    "telegram_url", "support_email", "maintenance_mode", "free_reward_currency", "coins_per_rupee", "coin_exchange_enabled", "claim_prize_enabled", "free_rewards_enabled",
    "daily_checkin_pts", "daily_checkin_currency", "welcome_pts", "welcome_currency",
    "famgateway_url", "famgateway_key",
    "update_enabled", "update_version", "update_title", "update_message",
    "update_primary_url", "update_force", "update_revision",
    "onboarding_cooldown_days", "referral_enabled", "referral_referrer_coins", "referral_new_user_coins", "referral_max_uses_per_user",
    "referral_base_url", "referral_share_text", "referral_title", "referral_subtitle",
    "theme_primary", "theme_secondary", "theme_background", "theme_surface",
}
VALID_TOUR_STATUSES = {"Active", "Live", "Completed", "Cancelled"}
VALID_TICKET_STATUSES = {"open", "answered", "closed"}
VALID_BUTTON_STYLES = {"primary", "success", "outline"}
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_SCREENSHOT_BYTES = 5 * 1024 * 1024

with app.app_context():
    db.create_all()
    ensure_schema_migrations()
    seed_initial_data(app.config)


@login_manager.user_loader
def load_user(user_id):
    if isinstance(user_id, str) and user_id.startswith("user:"):
        try:
            uid = int(user_id.split(":", 1)[1])
        except ValueError:
            return None
        return db.session.get(User, uid)
    return None


@login_manager.unauthorized_handler
def handle_unauthorized():
    if request.path.startswith("/api/"):
        next_page = _safe_next_url(request.headers.get("X-Current-Path") or "", "/dashboard")
        login_url = url_for("login_page", next=next_page) if next_page != "/dashboard" else url_for("login_page")
        return jsonify({
            "ok": False,
            "login_required": True,
            "error": "Please login first to continue.",
            "redirect": login_url,
        }), 401
    next_path = request.full_path.rstrip("?") if request.query_string else request.path
    return redirect(url_for("login_page", next=_safe_next_url(next_path, "/dashboard")))


RATE_BUCKETS = defaultdict(list)


def rate_limit(max_calls=30, window_seconds=60):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            ip = request.headers.get("X-Forwarded-For", request.remote_addr or "local").split(",")[0].strip()
            key = f"{fn.__name__}:{ip}"
            now = time.time()
            RATE_BUCKETS[key] = [t for t in RATE_BUCKETS[key] if now - t < window_seconds]
            if len(RATE_BUCKETS[key]) >= max_calls:
                return jsonify({"ok": False, "error": "Too many requests. Please slow down."}), 429
            RATE_BUCKETS[key].append(now)
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def get_csrf_token():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_hex(32)
    return session["_csrf_token"]


def verify_csrf():
    token = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
    if not token and request.is_json:
        data = request.get_json(silent=True) or {}
        token = data.get("csrf_token")
    expected = session.get("_csrf_token")
    return bool(expected and token and hmac.compare_digest(str(token), str(expected)))



def _safe_float(val, default=None):
    try:
        return round(float(val), 2)
    except (TypeError, ValueError):
        return default

def _safe_int(val, default=None):
    if val is None or str(val).strip() == "":
        return default
    try:
        return int(float(str(val).strip()))
    except (TypeError, ValueError):
        return default


def _is_safe_http_url(url, require_https=False, allow_relative=False):
    url = (url or "").strip()
    if not url:
        return True
    if allow_relative and url.startswith("/") and not url.startswith("//"):
        return True
    parsed = urlparse(url)
    allowed_schemes = ("https",) if require_https else ("https", "http")
    return parsed.scheme in allowed_schemes and bool(parsed.netloc)


def _normalize_datetime_str(raw):
    val = (raw or "").strip().replace("T", " ")
    return val[:16] if len(val) >= 16 else val


def _safe_next_url(target, fallback="/dashboard"):
    val = (target or "").strip()
    if not val or not val.startswith("/") or val.startswith("//") or val.startswith("/api/"):
        return fallback
    parsed = urlparse(val)
    if parsed.scheme or parsed.netloc:
        return fallback
    return val


def _detect_image_ext(header_bytes):
    if header_bytes.startswith(bytes.fromhex("89504e470d0a1a0a")):
        return ".png"
    if header_bytes.startswith(bytes.fromhex("ffd8ff")):
        return ".jpg"
    if len(header_bytes) >= 12 and header_bytes[:4] == b"RIFF" and header_bytes[8:12] == b"WEBP":
        return ".webp"
    return None


def _save_claim_screenshot(file_storage):
    if not file_storage or not file_storage.filename:
        return None, "Please upload a match result screenshot."
    orig_name = secure_filename(file_storage.filename)
    _, ext = os.path.splitext(orig_name.lower())
    if ext not in ALLOWED_IMAGE_EXTS:
        return None, "Only PNG, JPG, JPEG, or WEBP screenshots are allowed."

    data = file_storage.read(MAX_SCREENSHOT_BYTES + 1)
    if not data:
        return None, "Uploaded screenshot file is empty."
    if len(data) > MAX_SCREENSHOT_BYTES:
        return None, "Screenshot is too large (max 5 MB)."

    real_ext = _detect_image_ext(data[:16])
    if not real_ext:
        return None, "Invalid image file. Upload a real PNG, JPG, or WEBP screenshot."

    filename = f"claim_{uuid.uuid4().hex}{real_ext}"
    upload_dir = os.path.join(app.root_path, app.config["UPLOAD_CLAIMS_DIR"])
    os.makedirs(upload_dir, exist_ok=True)
    with open(os.path.join(upload_dir, filename), "wb") as f:
        f.write(data)
    return filename, None


@app.before_request
def before_request_checks():
    if request.method in ("POST", "PUT", "DELETE", "PATCH"):
        if request.path == "/api/payment/webhook":
            return
        if not verify_csrf():
            if request.path.startswith("/api/"):
                return jsonify({"ok": False, "error": "Invalid or missing CSRF token. Refresh the page."}), 403
            abort(403)

    if request.path.startswith(("/static/", "/admin", "/api/admin/", "/api/payment/webhook", "/favicon.ico", "/sw.js")):
        return
    if session.get("admin_id"):
        return
    try:
        row = db.session.get(PlatformSetting, "maintenance_mode")
        if row and row.value == "1":
            if request.path.startswith("/api/"):
                return jsonify({"ok": False, "error": "Platform is under maintenance. Try again soon."}), 503
            return render_template("error.html", code=503, title="Under Maintenance",
                                   message="ZX OM FF is currently being updated. Please check back shortly."), 503
    except Exception:
        pass


@app.after_request
def add_security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return resp


@app.errorhandler(403)
def err_403(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "Access denied or invalid CSRF token."}), 403
    return render_template("error.html", code=403, title="Access Denied",
                           message="Your session token expired or you do not have permission."), 403


@app.errorhandler(404)
def err_404(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "Endpoint not found."}), 404
    return render_template("error.html", code=404, title="Page Not Found",
                           message="The page you requested does not exist or was moved."), 404


@app.errorhandler(413)
def err_413(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "Uploaded file is too large (max 5 MB)."}), 413
    return render_template("error.html", code=413, title="File Too Large",
                           message="Upload a screenshot smaller than 5 MB."), 413


@app.errorhandler(500)
def err_500(e):
    db.session.rollback()
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "Internal server error."}), 500
    return render_template("error.html", code=500, title="Server Error",
                           message="An unexpected error occurred. Please try again."), 500


@app.route("/favicon.ico")
def favicon():
    return send_from_directory(app.static_folder, "images/logo.svg", mimetype="image/svg+xml")


@app.route("/sw.js")
def service_worker():
    resp = send_from_directory(app.static_folder, "sw.js", mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/uploads/claims/<path:filename>")
def serve_claim_screenshot(filename):
    safe = secure_filename(filename)
    if not safe or safe != filename:
        abort(404)
    is_admin = bool(session.get("admin_id"))
    if not is_admin:
        if not current_user.is_authenticated:
            abort(403)
        own = PrizeClaim.query.filter_by(screenshot_filename=safe, user_id=current_user.id).first()
        if not own:
            abort(403)
    upload_dir = os.path.join(app.root_path, app.config["UPLOAD_CLAIMS_DIR"])
    resp = send_from_directory(upload_dir, safe, as_attachment=False)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def get_settings_dict():
    return {r.key: r.value for r in PlatformSetting.query.all()}


def get_public_settings_dict():
    raw = get_settings_dict()
    return {k: v for k, v in raw.items() if k not in SECRET_SETTING_KEYS}


def make_ref(prefix="ZX"):
    return f"{prefix}-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"


def log_audit(admin_id, action, details=""):
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "local").split(",")[0].strip()
    db.session.add(AuditLog(admin_id=admin_id, action=action, details=details, ip_address=ip))


def adjust_wallet(user_id, amount, tx_type, description=""):
    amount = int(amount)
    wallet = Wallet.query.filter_by(user_id=user_id).first()
    if not wallet:
        wallet = Wallet(user_id=user_id, balance=0)
        db.session.add(wallet)
        db.session.flush()
    if amount < 0:
        updated = db.session.query(Wallet).filter(
            Wallet.user_id == user_id,
            Wallet.balance >= abs(amount)
        ).update({Wallet.balance: Wallet.balance + amount}, synchronize_session=False)
        if updated != 1:
            raise ValueError("Insufficient ₹ wallet balance. Please add money first.")
        db.session.expire(wallet)
        new_val = db.session.query(Wallet.balance).filter_by(user_id=user_id).scalar()
    elif amount > 0:
        db.session.query(Wallet).filter(Wallet.user_id == user_id).update(
            {Wallet.balance: Wallet.balance + amount}, synchronize_session=False
        )
        db.session.expire(wallet)
        new_val = db.session.query(Wallet.balance).filter_by(user_id=user_id).scalar()
    else:
        new_val = wallet.balance

    tx = WalletTransaction(
        ref_id=make_ref("TXN"),
        user_id=user_id,
        tx_type=tx_type,
        amount=amount,
        balance_after=new_val,
        description=description,
    )
    db.session.add(tx)
    return tx, new_val


def admin_required(roles=("superadmin", "moderator")):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not session.get("admin_id") or session.get("admin_role") not in roles:
                if request.path.startswith("/api/"):
                    return jsonify({"ok": False, "error": "Admin authorization required"}), 403
                return redirect(url_for("admin_login_page"))
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def _get_update_payload(include_disabled=False):
    s = get_settings_dict()
    enabled = s.get("update_enabled", "0") == "1"
    if not enabled and not include_disabled:
        return None
    buttons = UpdateButton.query.filter_by(is_active=True).order_by(
        UpdateButton.sort_order.asc(), UpdateButton.id.asc()
    ).all()
    primary_url = (s.get("update_primary_url") or "").strip()
    if primary_url and not _is_safe_http_url(primary_url):
        primary_url = ""
    return {
        "enabled": enabled,
        "revision": str(s.get("update_revision", "1")),
        "version": (s.get("update_version") or "1.0").strip(),
        "title": (s.get("update_title") or "Update Available").strip(),
        "message": (s.get("update_message") or "").strip(),
        "force": s.get("update_force", "0") == "1",
        "primary_url": primary_url,
        "buttons": [
            {"id": b.id, "label": b.label, "url": b.url, "style": b.style}
            for b in buttons
            if _is_safe_http_url(b.url)
        ],
    }


@app.context_processor
def inject_globals():
    public_site = get_public_settings_dict()
    wallet = None
    pending_claims_badge = 0
    if current_user.is_authenticated:
        wallet = Wallet.query.filter_by(user_id=current_user.id).first()
    if session.get("admin_id"):
        pending_claims_badge = PrizeClaim.query.filter_by(status="pending").count()
    return dict(
        site=public_site,
        wallet=wallet,
        csrf_token=get_csrf_token(),
        famgateway_ready=bool(get_famgateway_config()['url'] and get_famgateway_config()['key']),
        update_available=bool(public_site.get("update_enabled") == "1"),
        update_version=public_site.get("update_version", "1.0"),
        pending_claims_badge=pending_claims_badge,
        google_enabled=bool(app.config.get("GOOGLE_CLIENT_ID")),
    )


# ---------------------------------------------------------------------------
@app.route("/api/notifications/latest")
@login_required
def api_notifications_latest():
    items = Notification.query.filter(
        (Notification.user_id == current_user.id) | (Notification.user_id.is_(None))
    ).order_by(desc(Notification.id)).limit(5).all()
    return jsonify({"ok": True, "notifications": [
        {"id": n.id, "title": n.title, "message": n.message,
         "created_at": n.created_at.isoformat() if n.created_at else ""}
        for n in items
    ]})


# Player Alerts API (Room ID/Pass Immediate Popup + Vibrate + Update + New Match)
# ---------------------------------------------------------------------------
@app.route("/api/alerts/check")
def api_alerts_check():
    alert_meta = {}
    try:
        raw_meta = get_settings_dict().get("last_tour_alert") or ""
        if raw_meta:
            alert_meta = json.loads(raw_meta)
    except Exception:
        alert_meta = {}

    latest = None
    if alert_meta.get("id"):
        cand = db.session.get(Tournament, int(alert_meta["id"]))
        if cand and cand.status in ("Active", "Live"):
            latest = cand
    if not latest:
        latest = Tournament.query.filter(Tournament.status.in_(["Active", "Live"])).order_by(desc(Tournament.id)).first()

    new_tour = None
    if latest:
        new_tour = {
            "id": latest.id,
            "title": latest.title,
            "game": latest.game,
            "mode": latest.mode,
            "entry_fee": latest.entry_fee,
            "prize_pool": latest.prize_pool,
            "per_kill_reward": latest.per_kill_reward,
            "start_datetime": latest.start_datetime,
            "action": alert_meta.get("action", "new") if alert_meta.get("id") == latest.id else "new",
            "rev": alert_meta.get("rev", str(latest.id)) if alert_meta.get("id") == latest.id else str(latest.id),
        }

    room_alerts = []
    claim_updates = []
    if current_user.is_authenticated:
        joins = TournamentParticipant.query.filter_by(user_id=current_user.id).all()
        for j in joins:
            t = j.tournament
            if not t or t.status in ("Completed", "Cancelled"):
                continue
            # Deliver Room ID & Password immediately once Admin sets it
            if t.room_id and t.room_id.strip():
                room_alerts.append({
                    "id": t.id,
                    "title": t.title,
                    "room_id": t.room_id,
                    "room_password": t.room_password or "No Password",
                    "room_version": t.room_version or 1,
                    "start_datetime": t.start_datetime,
                })
        recent_claims = PrizeClaim.query.filter(
            PrizeClaim.user_id == current_user.id,
            PrizeClaim.status.in_(["approved", "rejected"]),
        ).order_by(desc(PrizeClaim.updated_at)).limit(5).all()
        for c in recent_claims:
            claim_updates.append({
                "id": c.id,
                "tournament_id": c.tournament_id,
                "tournament_title": c.tournament.title if c.tournament else f"Match #{c.tournament_id}",
                "status": c.status,
                "approved_amount": c.approved_amount,
                "admin_note": c.admin_note or "",
                "updated_at": c.updated_at.strftime("%Y%m%d%H%M%S") if c.updated_at else "",
            })

    return jsonify({
        "ok": True,
        "new_tournament": new_tour,
        "welcome_popup": (
            {
                "name": current_user.full_name,
                "telegram_url": get_settings_dict().get("telegram_url", "https://t.me/Zx_OM_FF_07"),
                "whatsapp_url": get_settings_dict().get("whatsapp_url", "https://wa.me/19289142507"),
            }
            if current_user.is_authenticated and (
                session.pop("zx_welcome_popup", False) or request.args.get("welcome") == "1"
            )
            else None
        ),
        "referral_popup": (
            session.pop("zx_referral_popup", None)
            if current_user.is_authenticated
            else None
        ),
        "room_alerts": room_alerts,
        "claim_updates": claim_updates,
        "broadcast_notif": (
            (lambda n: {
                "id": n.id,
                "title": n.title,
                "message": n.message,
                "created_at": n.created_at.strftime("%Y%m%d%H%M%S") if n.created_at else str(n.id),
            })(latest_b)
            if (current_user.is_authenticated and (latest_b := Notification.query.filter(Notification.user_id.is_(None)).order_by(desc(Notification.id)).first()))
            else None
        ),
        "update_alert": _get_update_payload(include_disabled=False),
    })


@app.route("/api/update/info")
def api_update_info():
    return jsonify({"ok": True, "update": _get_update_payload(include_disabled=False)})


# ---------------------------------------------------------------------------
# Admin Live Alerts API (Match Join Popup + Phone Vibrate + Prize Claim Alerts)
# ---------------------------------------------------------------------------
@app.route("/api/admin/alerts/check")
@admin_required()
def api_admin_alerts_check():
    latest_joins = TournamentParticipant.query.order_by(desc(TournamentParticipant.id)).limit(10).all()
    latest_claims = PrizeClaim.query.filter_by(status="pending").order_by(desc(PrizeClaim.id)).limit(10).all()
    return jsonify({
        "ok": True,
        "latest_joins": [
            {
                "id": j.id,
                "tournament_id": j.tournament_id,
                "tournament_title": j.tournament.title if j.tournament else f"Match #{j.tournament_id}",
                "player_name": j.user.full_name if j.user else "Player",
                "game_uid": j.game_uid or (j.user.game_uid if j.user else ""),
                "game_name": j.game_name or (j.user.game_name if j.user else ""),
                "entry_paid": j.entry_paid,
                "joined_at": j.joined_at.strftime("%H:%M:%S") if j.joined_at else "",
            }
            for j in latest_joins
        ],
        "latest_claims": [
            {
                "id": c.id,
                "tournament_id": c.tournament_id,
                "tournament_title": c.tournament.title if c.tournament else f"Match #{c.tournament_id}",
                "player_name": c.user.full_name if c.user else "Player",
                "game_uid": c.game_uid,
                "game_name": c.game_name,
                "rank_pos": c.rank_pos,
                "kills": c.kills,
                "suggested_amount": c.suggested_amount,
            }
            for c in latest_claims
        ],
        "counts": {
            "pending_deposits": DepositRequest.query.filter_by(status="pending").count() + PaymentOrder.query.filter_by(status="pending").count(),
            "pending_claims": PrizeClaim.query.filter_by(status="pending").count(),
            "open_tickets": SupportTicket.query.filter_by(status="open").count(),
        },
    })


# ---------------------------------------------------------------------------
# Player Pages
# ---------------------------------------------------------------------------
def _get_user_stats(user_id):
    my_matches = TournamentParticipant.query.filter_by(user_id=user_id).count()
    my_completed = (
        TournamentParticipant.query
        .join(Tournament, TournamentParticipant.tournament_id == Tournament.id)
        .filter(TournamentParticipant.user_id == user_id, Tournament.status == "Completed")
        .count()
    )
    my_kills = (
        db.session.query(func.coalesce(func.sum(MatchResult.kills), 0))
        .filter(MatchResult.user_id == user_id)
        .scalar() or 0
    )
    my_prizes = (
        db.session.query(func.coalesce(func.sum(MatchResult.reward_amount), 0))
        .filter(MatchResult.user_id == user_id)
        .scalar() or 0
    )
    return {
        "matches": int(my_matches),
        "completed": int(my_completed),
        "kills": int(my_kills),
        "prizes": int(my_prizes),
    }


@app.route("/")
def index():
    upcoming = Tournament.query.filter(Tournament.status.in_(["Active", "Live"])).order_by(Tournament.start_datetime.asc()).limit(6).all()
    stats = _get_user_stats(current_user.id) if current_user.is_authenticated else None
    return render_template("index.html", upcoming=upcoming, stats=stats, active_nav="home")


@app.route("/login")
def login_page():
    next_url = _safe_next_url(request.args.get("next"), "/dashboard")
    if current_user.is_authenticated:
        return redirect(next_url)
    return render_template("login.html", next_url=request.args.get("next", ""))



def _get_referral_settings():
    s = get_settings_dict()
    enabled = str(s.get("referral_enabled", "1")).strip().lower() not in {"0", "false", "no", "off"}
    try:
        ref_coins = max(0, int(float(s.get("referral_referrer_coins", 20))))
    except Exception:
        ref_coins = 20
    try:
        new_coins = max(0, int(float(s.get("referral_new_user_coins", 20))))
    except Exception:
        new_coins = 20
    base_url = (s.get("referral_base_url") or "").strip().rstrip("/")
    share_text = (s.get("referral_share_text") or "Join ZX OM FF Esports using my referral code {code} and get {coins} FREE coins! Register now: {link}").strip()
    title = (s.get("referral_title") or "Refer & Earn Coins").strip()
    subtitle = (s.get("referral_subtitle") or "Share your link with friends & both get bonus coins instantly!").strip()
    return {
        "enabled": enabled,
        "referrer_coins": ref_coins,
        "new_user_coins": new_coins,
        "base_url": base_url,
        "share_text": share_text,
        "title": title,
        "subtitle": subtitle,
    }


def _generate_referral_code(user_id=None):
    import secrets
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    nums = [str(i) for i in range(1, 11)]
    chars = list(letters) + nums
    for _ in range(50):
        code = "".join(secrets.choice(chars) for _ in range(8))
        if not User.query.filter_by(referral_code=code).first():
            return code
    return f"{secrets.choice(letters)}{secrets.choice(letters)}{secrets.randbelow(10)+1}{secrets.choice(letters)}9"


def _ensure_user_referral_code(user, force_regen=False):
    cur = (getattr(user, "referral_code", None) or "").strip()
    if force_regen or not cur or cur.startswith("ZX"):
        user.referral_code = _generate_referral_code(user.id)
        db.session.commit()
    return user.referral_code


@app.route("/register")
def register_page():
    next_url = _safe_next_url(request.args.get("next"), "/dashboard")
    ref_code = (request.args.get("ref") or request.args.get("referral") or request.args.get("code") or "").strip().upper()[:24]
    if ref_code:
        session["pending_ref_code"] = ref_code
    else:
        session.pop("pending_ref_code", None)
    if current_user.is_authenticated:
        session["zx_welcome_notif"] = True
        return redirect(next_url)
    ref_cfg = _get_referral_settings()
    return render_template("register.html", next_url=request.args.get("next", ""), ref_code=ref_code, ref_cfg=ref_cfg)


@app.route("/forgot-password")
def forgot_password_page():
    return render_template("forgot_password.html")


@app.route("/dashboard")
@login_required
def dashboard_page():
    upcoming = Tournament.query.filter(Tournament.status.in_(["Active", "Live"])).order_by(Tournament.start_datetime.asc()).limit(6).all()
    my_joins = TournamentParticipant.query.filter_by(user_id=current_user.id).order_by(desc(TournamentParticipant.joined_at)).limit(5).all()
    notifs = Notification.query.filter(
        (Notification.user_id == current_user.id) | (Notification.user_id.is_(None))
    ).order_by(desc(Notification.created_at)).limit(5).all()
    stats = _get_user_stats(current_user.id)
    return render_template("dashboard.html", upcoming=upcoming, my_joins=my_joins, notifs=notifs, stats=stats, active_nav="home")


@app.route("/tournaments")
def tournaments_page():
    game = request.args.get("game", "").strip()
    mode = request.args.get("mode", "").strip()
    status = request.args.get("status", "").strip()
    q = request.args.get("q", "").strip()
    query = Tournament.query
    if game:
        query = query.filter_by(game=game)
    if mode:
        query = query.filter_by(mode=mode)
    if status:
        query = query.filter_by(status=status)
    if q:
        query = query.filter(Tournament.title.ilike(f"%{q}%"))
    items = query.order_by(Tournament.start_datetime.asc()).all()
    return render_template("tournaments.html", tournaments=items, game=game, mode=mode, status=status, q=q, active_nav="tournaments")


@app.route("/tournament/<int:tid>")
def tournament_details_page(tid):
    t = db.session.get(Tournament, tid)
    if not t:
        abort(404)
    my_join = None
    my_claim = None
    if current_user.is_authenticated:
        my_join = TournamentParticipant.query.filter_by(tournament_id=tid, user_id=current_user.id).first()
        my_claim = PrizeClaim.query.filter_by(tournament_id=tid, user_id=current_user.id).first()
    participants = TournamentParticipant.query.filter_by(tournament_id=tid).order_by(TournamentParticipant.joined_at.asc()).all()
    results = MatchResult.query.filter_by(tournament_id=tid).order_by(MatchResult.rank_pos.asc()).all()
    return render_template(
        "tournament_details.html",
        t=t,
        is_joined=my_join is not None,
        my_join=my_join,
        my_claim=my_claim,
        participants=participants,
        results=results,
        active_nav="tournaments",
    )


@app.route("/wallet")
@login_required
def wallet_page():
    wallet = Wallet.query.filter_by(user_id=current_user.id).first()
    txns = WalletTransaction.query.filter_by(user_id=current_user.id).order_by(desc(WalletTransaction.created_at)).limit(50).all()
    today = datetime.now().strftime("%Y-%m-%d")
    checked_in = current_user.last_checkin_date == today
    return render_template(
        "wallet.html",
        wallet=wallet,
        txns=txns,
        checked_in=checked_in,
        check_order=(request.args.get("check_order") or "").strip(),
        active_nav="account",
    )


@app.route("/payment/return")
@login_required
def payment_return_page():
    order_id = (request.args.get("order_id") or "").strip()
    if order_id:
        return redirect(url_for("wallet_page", check_order=order_id))
    return redirect(url_for("wallet_page"))


@app.route("/add-balance")
@login_required
def add_balance_page():
    today = datetime.now().strftime("%Y-%m-%d")
    checked_in = current_user.last_checkin_date == today
    daily_pts = _safe_float(get_settings_dict().get("daily_checkin_pts"), 25) or 25
    rewards = Reward.query.filter_by(is_active=True).order_by(Reward.id.asc()).all()
    claims = RewardClaim.query.filter_by(user_id=current_user.id).all()
    claimed_reward_ids = {c.reward_id for c in claims if c.reward_id is not None}
    return render_template(
        "add_balance.html",
        checked_in=checked_in,
        daily_pts=daily_pts,
        rewards=rewards,
        claimed_reward_ids=claimed_reward_ids,
        active_nav="wallet",
    )


@app.route("/api/rewards/<int:reward_id>/claim", methods=["POST"])
@login_required
@rate_limit(15, 60)
def api_claim_reward_offer(reward_id):
    if get_settings_dict().get("free_rewards_enabled", "1") != "1":
        return jsonify({"ok": False, "error": "Free Reward Offers are currently disabled by Admin."}), 403
    reward = db.session.get(Reward, reward_id)
    if not reward or not reward.is_active:
        return jsonify({"ok": False, "error": "Reward offer not found."}), 404
    claim_key = f"offer:{current_user.id}:{reward.id}"
    if RewardClaim.query.filter_by(claim_key=claim_key).first():
        return jsonify({"ok": False, "error": "Already claimed this free reward offer."}), 409
    try:
        amt = max(0, int(reward.amount or 0))
        db.session.add(RewardClaim(
            user_id=current_user.id,
            reward_id=reward.id,
            claim_key=claim_key,
            amount=amt,
            status="approved",
        ))
        if get_settings_dict().get("free_reward_currency", "coin") == "coin":
            new_coins = adjust_coins(current_user.id, max(1, int(round(float(amt)))))
            db.session.commit()
            return jsonify({"ok": True, "coins": new_coins, "message": f"Claimed +{max(1, int(round(float(amt))))} Coins!"})
        _, new_bal = adjust_wallet(current_user.id, amt, "Reward", f"Free Reward: {reward.title}")
        db.session.commit()
        return jsonify({"ok": True, "message": f"Claimed +₹{amt} free reward!", "balance": new_bal})
    except IntegrityError:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Already claimed this free reward offer."}), 409


@app.route("/tasks")
@login_required
def tasks_page():
    tasks = Task.query.filter_by(is_active=True).order_by(Task.id.asc()).all()
    claimed_keys = {c.claim_key for c in RewardClaim.query.filter_by(user_id=current_user.id).all()}
    return render_template("tasks.html", tasks=tasks, claimed_keys=claimed_keys, active_nav="tasks")


@app.route("/leaderboard")
def leaderboard_page():
    rows = db.session.query(
        User,
        func.coalesce(func.sum(MatchResult.points), 0).label("total_points"),
        func.count(MatchResult.id).label("matches_played"),
        func.coalesce(func.sum(db.case((MatchResult.rank_pos == 1, 1), else_=0)), 0).label("wins"),
    ).outerjoin(MatchResult, MatchResult.user_id == User.id).group_by(User.id).order_by(
        desc("total_points"), desc("wins")
    ).limit(30).all()
    return render_template("leaderboard.html",
        custom_entries=LeaderboardEntry.query.order_by(desc(LeaderboardEntry.prize_won), desc(LeaderboardEntry.kills), desc(LeaderboardEntry.wins)).all(), leaders=rows, active_nav="leaderboard")


@app.route("/settings")
def settings_page():
    # Settings has been consolidated into the Account/Profile screen.
    if current_user.is_authenticated:
        return redirect(url_for("profile_page"))
    return redirect(url_for("login_page"))


@app.route("/profile")
@login_required
def profile_page():
    my_joins = TournamentParticipant.query.filter_by(user_id=current_user.id).order_by(desc(TournamentParticipant.joined_at)).limit(10).all()
    my_claims = PrizeClaim.query.filter_by(user_id=current_user.id).order_by(desc(PrizeClaim.created_at)).limit(10).all()
    return render_template("profile.html", my_joins=my_joins, my_claims=my_claims, active_nav="account")


@app.route("/matches")
@login_required
def my_matches_page():
    tab = (request.args.get("tab") or "joined").strip().lower()
    if tab == "results":
        results = MatchResult.query.filter_by(user_id=current_user.id).order_by(desc(MatchResult.created_at)).all()
        return render_template("account_page.html", page="results", page_title="My Results", page_icon="🏆", page_subtitle="Your verified tournament performance, all in one place.", results=results, active_nav="account")
    my_joins = TournamentParticipant.query.filter_by(user_id=current_user.id).order_by(desc(TournamentParticipant.joined_at)).all()
    return render_template("account_page.html", page="joined", page_title="My Joined Matches", page_icon="🎮", page_subtitle="Your tournament registrations and match activity.", joins=my_joins, active_nav="account")


@app.route("/account/page/<page>")
@login_required
def account_information_page(page):
    pages = {
        "achievements": ("Achievements", "🎖️", "Your progress, milestones and competitive highlights."),
        "vip": ("VIP Membership", "👑", "A premium experience for dedicated players."),
        "privacy": ("Privacy Policy", "🛡️", "Understand how account and tournament information is used."),
        "terms": ("Terms & Conditions", "📄", "The basic rules for a fair and safe tournament experience."),
        "about": ("About Us", "ⓘ", "Learn more about the ZX OM FF esports community."),
        "settings": ("Settings", "⚙️", "Manage your profile, security and preferences."),
    }
    if page not in pages:
        abort(404)
    extra = {}
    if page == "achievements":
        results = MatchResult.query.filter_by(user_id=current_user.id).all()
        extra.update(joined_count=TournamentParticipant.query.filter_by(user_id=current_user.id).count(), result_count=len(results), wins=sum(1 for r in results if r.rank_pos == 1), kills=sum(r.kills or 0 for r in results))
    title, icon, subtitle = pages[page]
    return render_template("account_page.html", page=page, page_title=title, page_icon=icon, page_subtitle=subtitle, active_nav="account", **extra)


@app.route("/faq")
@login_required
def faq_page():
    return render_template("faq.html", active_nav="account")


@app.route("/support")
@login_required
def support_page():
    tickets = SupportTicket.query.filter_by(user_id=current_user.id).order_by(desc(SupportTicket.created_at)).all()
    return render_template("support.html", tickets=tickets, active_nav="home")


# ---------------------------------------------------------------------------
# Auth APIs
# ---------------------------------------------------------------------------
@app.route("/api/register", methods=["POST"])
@rate_limit(15, 60)
def api_register():
    d = request.get_json(silent=True) or request.form or {}
    full_name = (d.get("full_name") or "").strip()
    email = (d.get("email") or "").strip().lower()
    phone = (d.get("phone") or d.get("phone_number") or d.get("mobile") or "").strip()[:30]
    password = d.get("password") or ""
    game_name = (d.get("game_name") or "").strip()
    game_uid = (d.get("game_uid") or "").strip()
    mobile_number = (d.get("mobile_number") or "").strip()
    ref_code_input = (d.get("referral_code") or d.get("ref") or "").strip().upper()[:24]

    if len(full_name) < 2:
        return jsonify({"ok": False, "error": "Enter your full name."}), 400
    if "@" not in email or "." not in email:
        return jsonify({"ok": False, "error": "Enter a valid email address."}), 400
    if len(password) < 6:
        return jsonify({"ok": False, "error": "Password must be at least 6 characters."}), 400
    if not game_name or not game_uid:
        return jsonify({"ok": False, "error": "Game Name and Game UID are required."}), 400
    if not game_uid.isdigit():
        return jsonify({"ok": False, "error": "Game UID must contain numbers only (0-9)."}), 400
    if User.query.filter_by(email=email).first():
        return jsonify({"ok": False, "error": "An account with this email already exists."}), 409

    try:
        ref_cfg = _get_referral_settings()
        referrer = None
        if ref_cfg["enabled"] and ref_code_input:
            referrer = User.query.filter(db.func.upper(User.referral_code) == ref_code_input).first()
            if not referrer:
                referrer = User.query.filter_by(account_code=ref_code_input).first()

        user = User(
            account_code=_generate_account_code(),
            referral_code=_generate_referral_code(),
            referred_by_id=referrer.id if referrer else None,
            full_name=full_name, email=email,
            phone=phone,
            password_hash=generate_password_hash(password),
            game_name=game_name, game_uid=game_uid, mobile_number=mobile_number,
        )
        db.session.add(user)
        db.session.flush()
        db.session.add(Wallet(user_id=user.id, balance=0))
        db.session.flush()

        welcome_inr = _safe_int(get_settings_dict().get("welcome_pts"), 0) or 0
        if welcome_inr > 0:
            if get_settings_dict().get("welcome_currency", "inr") == "coin":
                adjust_coins(user.id, max(1, int(round(float(welcome_inr)))))
            else:
                adjust_wallet(user.id, welcome_inr, "Welcome", "Welcome Bonus")

        db.session.add(Notification(
            user_id=user.id,
            title="Welcome to ZX OM FF",
            message="Add ₹ balance in Wallet to join Free Fire & Call of Duty tournaments.",
        ))
        ref_limit_ok = True
        if referrer and ref_cfg.get("max_uses", 0) > 0:
            used_count = ReferralRecord.query.filter_by(referrer_id=referrer.id).count()
            if used_count >= ref_cfg["max_uses"]:
                ref_limit_ok = False
        if referrer and referrer.id != user.id and ref_cfg["enabled"] and ref_limit_ok:
            ref_coins = ref_cfg["referrer_coins"]
            new_coins = ref_cfg["new_user_coins"]
            if ref_coins > 0:
                adjust_coins(referrer.id, ref_coins)
                db.session.add(Notification(
                    user_id=referrer.id,
                    title="Referral Bonus Earned!",
                    message=f"{user.full_name} joined using your referral code ({referrer.referral_code}). You earned +{ref_coins} Coins!",
                ))
            if new_coins > 0:
                adjust_coins(user.id, new_coins)
                db.session.add(Notification(
                    user_id=user.id,
                    title="Referral Bonus Received!",
                    message=f"You used referral code {referrer.referral_code} and received +{new_coins} Coins!",
                ))
            db.session.add(ReferralRecord(
                referrer_id=referrer.id,
                referred_id=user.id,
                referral_code=referrer.referral_code or ref_code_input,
                referrer_coins=ref_coins,
                referred_coins=new_coins,
                status="rewarded",
            ))
            session.pop("pending_ref_code", None)

        db.session.add(LeaderboardEntry(
            player_name=(getattr(user, "nickname", None) or user.full_name or "Player")[:120],
            game_uid=(getattr(user, "game_uid", None) or "")[:60],
            matches_played=0,
            wins=0,
            kills=0,
            prize_won=0.0,
        ))
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"ok": False, "error": "An account with this email already exists."}), 409

    login_user(user, remember=True)
    session["zx_welcome_popup"] = True
    red = _safe_next_url(d.get("next"), "/dashboard")
    sep = "&" if "?" in red else "?"
    return jsonify({"ok": True, "message": "Account created! Welcome to ZX OM FF.", "redirect": f"{red}{sep}welcome=1"})

@app.route("/api/login", methods=["POST"])
@rate_limit(20, 60)
def api_login():
    d = request.get_json(silent=True) or request.form or {}
    email = (d.get("email") or "").strip().lower()
    password = d.get("password") or ""
    remember = bool(d.get("remember"))
    user = User.query.filter_by(email=email).first()
    if not user or not check_password_hash(user.password_hash, password):
        return jsonify({"ok": False, "error": "Invalid email or password."}), 401
    if not user.is_active_user:
        return jsonify({"ok": False, "error": "Your account is suspended. Contact support."}), 403
    login_user(user, remember=remember)
    session["zx_welcome_popup"] = True
    return jsonify({"ok": True, "message": "Login successful!", "redirect": _safe_next_url(d.get("next"), "/dashboard")})


@app.route("/api/logout", methods=["POST"])
@login_required
def api_logout():
    logout_user()
    return jsonify({"ok": True, "redirect": "/"})


@app.route("/api/forgot-password", methods=["POST"])
@rate_limit(10, 60)
def api_forgot_password():
    d = request.get_json(silent=True) or request.form or {}
    email = (d.get("email") or "").strip().lower()
    new_pw = d.get("new_password") or ""
    token = (d.get("reset_token") or "").strip().upper()
    if "@" not in email:
        return jsonify({"ok": False, "error": "Enter a valid email address."}), 400
    user = User.query.filter_by(email=email).first()
    if not user:
        return jsonify({"ok": True, "message": "If an account exists, a reset code has been generated."})
    if not token:
        user.reset_token = secrets.token_hex(4).upper()
        db.session.commit()
        return jsonify({"ok": True, "message": "Reset code generated. Contact ZX OM FF support to receive it."})
    if not user.reset_token or not hmac.compare_digest(user.reset_token, token) or len(new_pw) < 6:
        return jsonify({"ok": False, "error": "Invalid reset code or password too short (min 6 chars)."}), 400
    user.password_hash = generate_password_hash(new_pw)
    user.reset_token = None
    db.session.commit()
    return jsonify({"ok": True, "message": "Password reset successful! You can now login."})


@app.route("/api/profile/update", methods=["POST"])
@login_required
def api_profile_update():
    d = request.get_json(silent=True) or request.form or {}
    full_name = (d.get("full_name") or "").strip()
    game_name = (d.get("game_name") or "").strip()
    game_uid = (d.get("game_uid") or "").strip()
    mobile_number = (d.get("mobile_number") or "").strip()
    if len(full_name) < 2 or not game_name or not game_uid:
        return jsonify({"ok": False, "error": "Full Name, Game Name, and Game UID are required."}), 400
    current_user.full_name = full_name
    current_user.game_name = game_name
    current_user.game_uid = game_uid
    current_user.mobile_number = mobile_number
    _ph = (d.get("phone") or d.get("phone_number") or d.get("mobile") or "").strip()[:30]
    if _ph or "phone" in d:
        current_user.phone = _ph
    db.session.commit()
    return jsonify({"ok": True, "message": "Profile updated successfully!"})



ALLOWED_AVATAR_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_AVATAR_BYTES = 10 * 1024 * 1024


def _save_avatar_image(file_storage):
    if not file_storage or not file_storage.filename:
        return None, "Please select an image file."
    _, ext = os.path.splitext(secure_filename(file_storage.filename).lower())
    if ext not in ALLOWED_AVATAR_EXTS:
        return None, "Only PNG, JPG, JPEG, or WEBP images are allowed."
    data = file_storage.read(MAX_AVATAR_BYTES + 1)
    if not data:
        return None, "Uploaded image is empty."
    if len(data) > MAX_AVATAR_BYTES:
        return None, "Avatar image must be 10 MB or smaller."
    real_ext = _detect_image_ext(data[:16])
    if not real_ext:
        return None, "Invalid image file."
    avatar_dir = os.path.join(app.root_path, "static", "uploads", "avatars")
    os.makedirs(avatar_dir, exist_ok=True)
    out_name = f"avatar_{current_user.id}_{uuid.uuid4().hex[:8]}{real_ext}"
    with open(os.path.join(avatar_dir, out_name), "wb") as f:
        f.write(data)
    return out_name, None

@app.route("/api/profile/avatar", methods=["POST"])
@login_required
def api_profile_avatar():
    out_name, err = _save_avatar_image(request.files.get("avatar"))
    if err:
        return jsonify({"ok": False, "error": err}), 400
    old_avatar = (current_user.avatar or "").strip()
    if old_avatar.startswith("/static/uploads/avatars/"):
        old_path = os.path.join(app.root_path, "static", "uploads", "avatars", os.path.basename(old_avatar))
        if os.path.isfile(old_path):
            try:
                os.remove(old_path)
            except OSError:
                pass
    current_user.avatar = f"/static/uploads/avatars/{out_name}"
    _pd = request.get_json(silent=True) or request.form or {}
    _ph = (_pd.get("phone") or _pd.get("phone_number") or _pd.get("mobile") or "").strip()[:30]
    if _ph and hasattr(current_user, "phone"):
        current_user.phone = _ph
    db.session.commit()
    return jsonify({"ok": True, "message": "Profile photo updated!", "avatar_url": current_user.avatar})
@app.route("/api/profile/password", methods=["POST"])
@login_required
def api_profile_password():
    d = request.get_json(silent=True) or request.form or {}
    cur_pw = d.get("current_password") or ""
    new_pw = d.get("new_password") or ""
    if not check_password_hash(current_user.password_hash, cur_pw):
        return jsonify({"ok": False, "error": "Current password is incorrect."}), 400
    if len(new_pw) < 6:
        return jsonify({"ok": False, "error": "New password must be at least 6 characters."}), 400
    current_user.password_hash = generate_password_hash(new_pw)
    db.session.commit()
    return jsonify({"ok": True, "message": "Password updated successfully!"})


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Match Join (with Game UID & Game Name) + Completed Match Prize Claim + Screenshot
# ---------------------------------------------------------------------------
@app.route("/api/tournament/<int:tid>/join", methods=["POST"])
@login_required
@rate_limit(15, 60)
def api_join_tournament(tid):
    d = request.get_json(silent=True) or request.form or {}
    raw_uid = d.get("game_uid") if "game_uid" in d else current_user.game_uid
    raw_name = d.get("game_name") if "game_name" in d else current_user.game_name
    game_uid = (raw_uid or "").strip()[:40]
    game_name = (raw_name or "").strip()[:80]

    if not game_uid:
        return jsonify({"ok": False, "error": "Please enter your Game UID."}), 400
    if not game_name:
        return jsonify({"ok": False, "error": "Please enter your Game Name."}), 400

    try:
        t = db.session.get(Tournament, tid)
        if not t:
            return jsonify({"ok": False, "error": "Tournament not found."}), 404
        if t.status != "Active":
            return jsonify({"ok": False, "error": f"Cannot join: status is {t.status}."}), 400
        if TournamentParticipant.query.filter_by(tournament_id=tid, user_id=current_user.id).first():
            return jsonify({"ok": False, "error": "You have already joined this tournament."}), 409

        wallet = Wallet.query.filter_by(user_id=current_user.id).first()
        bal = wallet.balance if wallet else 0
        if t.entry_fee > 0 and bal < t.entry_fee:
            return jsonify({
                "ok": False,
                "payment_required": True,
                "entry_fee": t.entry_fee,
                "balance": bal,
                "error": f"Payment required! You need ₹{t.entry_fee} to join (Balance: ₹{bal})."
            }), 402

        reserved = db.session.query(Tournament).filter(
            Tournament.id == tid,
            Tournament.status == "Active",
            Tournament.joined_count < Tournament.total_slots,
        ).update({Tournament.joined_count: Tournament.joined_count + 1}, synchronize_session=False)
        if reserved != 1:
            db.session.rollback()
            return jsonify({"ok": False, "error": "Tournament is full."}), 400

        if t.entry_fee > 0:
            adjust_wallet(current_user.id, -t.entry_fee, "Entry", f"Paid ₹{t.entry_fee} for {t.title}")

        # Keep user's latest Game UID & Game Name saved on profile too
        current_user.game_uid = game_uid
        current_user.game_name = game_name

        db.session.add(TournamentParticipant(
            tournament_id=tid,
            user_id=current_user.id,
            game_uid=game_uid,
            game_name=game_name,
            entry_paid=t.entry_fee,
        ))
        db.session.add(Notification(
            user_id=current_user.id,
            title="Match Joined",
            message=f"Paid ₹{t.entry_fee} and joined {t.title} ({game_name} · {game_uid}). Room ID & Password notification will arrive when Admin releases them.",
        ))
        _d = request.get_json(silent=True) or request.form or {}
        _ph = (_d.get("phone") or _d.get("phone_number") or _d.get("mobile") or "").strip()[:30]
        if "phone" in _d or "phone_number" in _d or "mobile" in _d:
            current_user.phone = _ph
        db.session.commit()
        return jsonify({"ok": True, "message": f"Payment ₹{t.entry_fee} successful! Joined {t.title}."})
    except IntegrityError:
        db.session.rollback()
        return jsonify({"ok": False, "error": "You have already joined this tournament."}), 409
    except ValueError as ve:
        db.session.rollback()
        return jsonify({"ok": False, "payment_required": True, "error": str(ve)}), 402
    except Exception:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Could not join tournament."}), 500

@app.route("/api/tournament/<int:tid>/claim-prize", methods=["POST"])
@login_required
@rate_limit(10, 60)
def api_claim_prize(tid):
    if get_settings_dict().get("claim_prize_enabled", "1") != "1":
        return jsonify({"ok": False, "error": "Prize claims are currently disabled by Admin."}), 403
    t = db.session.get(Tournament, tid)
    if not t:
        return jsonify({"ok": False, "error": "Tournament not found."}), 404
    if t.status != "Completed":
        return jsonify({"ok": False, "error": "Prize claim opens after the match is marked Completed."}), 400

    participant = TournamentParticipant.query.filter_by(tournament_id=tid, user_id=current_user.id).first()
    if not participant:
        return jsonify({"ok": False, "error": "Only joined players can claim prizes for this match."}), 403

    if PrizeClaim.query.filter_by(tournament_id=tid, user_id=current_user.id).first():
        return jsonify({"ok": False, "error": "You have already submitted a prize claim for this match."}), 409

    rank_pos = _safe_int(request.form.get("rank_pos"), 1)
    kills = _safe_int(request.form.get("kills"), 0)
    upi_id = (request.form.get("upi_id") or "").strip()[:100]
    note = (request.form.get("note") or "").strip()[:255]
    if rank_pos is None or rank_pos < 1 or kills is None or kills < 0:
        return jsonify({"ok": False, "error": "Enter a valid rank (1+) and kills count (0+)."}), 400

    filename, err = _save_claim_screenshot(request.files.get("screenshot"))
    if err:
        return jsonify({"ok": False, "error": err}), 400

    suggested = kills * max(0, int(t.per_kill_reward or 0))
    try:
        claim = PrizeClaim(
            tournament_id=tid,
            user_id=current_user.id,
            game_uid=participant.game_uid or current_user.game_uid,
            game_name=participant.game_name or current_user.game_name,
            rank_pos=rank_pos,
            kills=kills,
            suggested_amount=suggested,
            upi_id=upi_id,
            note=note,
            screenshot_filename=filename,
            status="pending",
        )
        db.session.add(claim)
        db.session.add(Notification(
            user_id=current_user.id,
            title="Prize Claim Submitted",
            message=f"Your screenshot for {t.title} (#{rank_pos}, {kills} kills) is under admin verification.",
        ))
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"ok": False, "error": "You have already submitted a prize claim for this match."}), 409

    return jsonify({
        "ok": True,
        "message": "Prize claim & screenshot submitted! Admin will verify and credit your prize.",
    })


@app.route("/api/wallet/checkin", methods=["POST"])
@login_required
def api_daily_checkin():
    today = datetime.now().strftime("%Y-%m-%d")
    claim_key = f"daily:{current_user.id}:{today}"
    if current_user.last_checkin_date == today or RewardClaim.query.filter_by(claim_key=claim_key).first():
        return jsonify({"ok": False, "error": "Already claimed today's check-in bonus."}), 400
    amt = _safe_float(get_settings_dict().get("daily_checkin_pts"), 2) or 0
    if float(amt or 0) <= 0:
        return jsonify({"ok": False, "error": "Daily bonus is currently disabled."}), 400
    try:
        current_user.last_checkin_date = today
        db.session.add(RewardClaim(user_id=current_user.id, claim_key=claim_key, amount=amt, status="approved"))
        if get_settings_dict().get("daily_checkin_currency", "coin") != "inr":
            _c_add = max(1, int(round(float(amt))))
            new_coins = adjust_coins(current_user.id, _c_add)
            db.session.commit()
            return jsonify({"ok": True, "coins": new_coins, "message": f"Claimed +{_c_add} Coins!"})
        _, new_bal = adjust_wallet(current_user.id, amt, "Daily", f"Daily Check-In ({today})")
        db.session.commit()
        return jsonify({"ok": True, "message": f"Claimed +₹{amt} Daily Bonus!", "balance": new_bal})
    except IntegrityError:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Already claimed today's check-in bonus."}), 400


@app.route("/api/tasks/<int:task_id>/claim", methods=["POST"])
@login_required
def api_claim_task(task_id):
    task = db.session.get(Task, task_id)
    if not task or not task.is_active:
        return jsonify({"ok": False, "error": "Task not found."}), 404
    claim_key = f"task:{current_user.id}:{task.id}"
    if RewardClaim.query.filter_by(claim_key=claim_key).first():
        return jsonify({"ok": False, "error": "Task reward already claimed."}), 409
    try:
        db.session.add(RewardClaim(user_id=current_user.id, claim_key=claim_key, amount=task.reward_amount, status="approved"))
        if task.reward_amount > 0:
            adjust_wallet(current_user.id, task.reward_amount, "Task", f"Completed task: {task.title}")
        db.session.commit()
        return jsonify({"ok": True, "message": f"Earned +₹{task.reward_amount} in your Wallet!"})
    except IntegrityError:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Task reward already claimed."}), 409


@app.route("/api/support/create", methods=["POST"])
@login_required
def api_support_create():
    d = request.get_json(silent=True) or request.form or {}
    subject = (d.get("subject") or "").strip()
    message = (d.get("message") or "").strip()
    if len(subject) < 3 or len(message) < 5:
        return jsonify({"ok": False, "error": "Enter a clear subject and message."}), 400
    db.session.add(SupportTicket(user_id=current_user.id, subject=subject[:160], message=message))
    db.session.commit()
    return jsonify({"ok": True, "message": "Support ticket submitted!"})


# ---------------------------------------------------------------------------
# ADMIN PANEL (/admin)
# ---------------------------------------------------------------------------
@app.route("/admin/login", methods=["GET", "POST"])
def admin_login_page():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        pw = request.form.get("password") or ""
        adm = Admin.query.filter(func.lower(Admin.email) == email, Admin.is_active.is_(True)).first()
        if adm and check_password_hash(adm.password_hash, pw):
            session["admin_id"] = adm.id
            session["admin_role"] = adm.role
            session["admin_name"] = adm.name
            log_audit(adm.id, "admin_login", f"Admin logged in: {email}")
            db.session.commit()
            return redirect(url_for("admin_dashboard_page"))
        return render_template("admin/login.html", error="Invalid admin credentials.")
    return render_template("admin/login.html")


@app.route("/admin/logout", methods=["POST"])
@admin_required()
def admin_logout():
    log_audit(session.get("admin_id"), "admin_logout", "Admin logged out")
    db.session.commit()
    session.pop("admin_id", None)
    session.pop("admin_role", None)
    session.pop("admin_name", None)
    return redirect(url_for("admin_login_page"))


@app.route("/admin")
@admin_required()
def admin_dashboard_page():
    stats = {
        "total_users": User.query.count(),
        "active_users": User.query.filter_by(is_active_user=True).count(),
        "total_tournaments": Tournament.query.count(),
        "active_tournaments": Tournament.query.filter(Tournament.status.in_(["Active", "Live"])).count(),
        "completed_matches": Tournament.query.filter_by(status="Completed").count(),
        "total_participants": TournamentParticipant.query.count(),
        "pending_tickets": SupportTicket.query.filter_by(status="open").count(),
        "pending_claims": PrizeClaim.query.filter_by(status="pending").count(),
        "pending_deposits": DepositRequest.query.filter_by(status="pending").count() + PaymentOrder.query.filter_by(status="pending").count(),
        "total_prizes": db.session.query(func.coalesce(func.sum(MatchResult.reward_amount), 0)).scalar() or 0,
    }
    recent_users = User.query.order_by(desc(User.created_at)).limit(5).all()
    recent_joins = TournamentParticipant.query.order_by(desc(TournamentParticipant.joined_at)).limit(5).all()
    recent_tickets = SupportTicket.query.order_by(desc(SupportTicket.created_at)).limit(5).all()
    recent_tours = Tournament.query.order_by(desc(Tournament.id)).limit(6).all()
    chart_labels = [t.title[:16] for t in recent_tours]
    chart_data = [t.joined_count for t in recent_tours]
    return render_template("admin/dashboard.html", stats=stats,
                           recent_users=recent_users, recent_joins=recent_joins,
                           recent_tickets=recent_tickets,
                           chart_labels=chart_labels, chart_data=chart_data, admin_page="dashboard")


@app.route("/admin/users")
@admin_required()
def admin_users_page():
    q = (request.args.get("q") or "").strip()
    status = request.args.get("status", "").strip()
    query = User.query
    if q:
        query = query.filter((User.full_name.ilike(f"%{q}%")) | (User.email.ilike(f"%{q}%")) | (User.game_uid.ilike(f"%{q}%")))
    if status == "active":
        query = query.filter_by(is_active_user=True)
    elif status == "suspended":
        query = query.filter_by(is_active_user=False)
    users = query.order_by(desc(User.created_at)).limit(100).all()
    return render_template("admin/users.html", users=users, q=q, status=status, admin_page="users")


@app.route("/admin/tournaments")
@admin_required()
def admin_tournaments_page():
    tournaments = Tournament.query.order_by(desc(Tournament.created_at)).all()
    prize_notes = {
        r.key.replace("tour_prize_note_", ""): r.value
        for r in PlatformSetting.query.filter(PlatformSetting.key.like("tour_prize_note_%")).all()
    }
    return render_template("admin/tournaments.html", tournaments=tournaments, prize_notes=prize_notes, admin_page="tournaments")


@app.route("/admin/participants")
@admin_required()
def admin_participants_page():
    tid = request.args.get("tid", type=int)
    query = TournamentParticipant.query
    if tid:
        query = query.filter_by(tournament_id=tid)
    participants = query.order_by(desc(TournamentParticipant.joined_at)).limit(100).all()
    tournaments = Tournament.query.order_by(desc(Tournament.id)).all()
    return render_template("admin/participants.html", participants=participants, tournaments=tournaments, tid=tid, admin_page="participants")


@app.route("/admin/claims")
@admin_required()
def admin_claims_page():
    status = (request.args.get("status") or "").strip()
    query = PrizeClaim.query
    if status in ("pending", "approved", "rejected"):
        query = query.filter_by(status=status)
    claims = query.order_by(
        db.case((PrizeClaim.status == "pending", 0), else_=1),
        desc(PrizeClaim.created_at),
    ).limit(100).all()
    return render_template("admin/claims.html", claims=claims, status=status, admin_page="claims")


@app.route("/admin/results")
@admin_required()
def admin_results_page():
    results = MatchResult.query.order_by(desc(MatchResult.created_at)).limit(100).all()
    tournaments = Tournament.query.order_by(desc(Tournament.id)).all()
    users = User.query.order_by(User.full_name.asc()).all()
    return render_template("admin/results.html", results=results, tournaments=tournaments, users=users, admin_page="results")


@app.route("/admin/wallet")
@admin_required()
def admin_wallet_page():
    users = User.query.order_by(User.full_name.asc()).all()
    txns = WalletTransaction.query.order_by(desc(WalletTransaction.created_at)).limit(80).all()
    return render_template("admin/wallet.html", users=users, txns=txns, admin_page="wallet")


@app.route("/admin/settings")
@admin_required(roles=("superadmin",))
def admin_settings_page():
    fg = get_famgateway_config()
    return render_template("admin/settings.html", cfg=get_public_settings_dict(), key_configured=bool(fg["key"]), url_configured=bool(fg["url"]), admin_page="settings")


@app.route("/admin/rewards")
@admin_required()
def admin_rewards_page():
    claims = RewardClaim.query.order_by(desc(RewardClaim.created_at)).limit(50).all()
    return render_template("admin/rewards.html",
        offers=Reward.query.order_by(Reward.id.asc()).all(), claims=claims, admin_page="rewards")


@app.route("/admin/tasks")
@admin_required()
def admin_tasks_page():
    tasks = Task.query.order_by(desc(Task.id)).all()
    return render_template("admin/tasks.html", tasks=tasks, admin_page="tasks")


@app.route("/admin/tickets")
@admin_required()
def admin_tickets_page():
    tickets = SupportTicket.query.order_by(desc(SupportTicket.created_at)).all()
    return render_template("admin/tickets.html", tickets=tickets, admin_page="tickets")


@app.route("/admin/notifications")
@admin_required()
def admin_notifications_page():
    notifs = Notification.query.order_by(desc(Notification.created_at)).limit(50).all()
    users = User.query.order_by(User.full_name.asc()).all()
    return render_template("admin/notifications.html", notifs=notifs, users=users, admin_page="notifications", timedelta=timedelta)


@app.route("/admin/updates")
@admin_required()
def admin_updates_page():
    buttons = UpdateButton.query.order_by(UpdateButton.sort_order.asc(), UpdateButton.id.asc()).all()
    return render_template(
        "admin/updates.html",
        cfg=get_public_settings_dict(),
        buttons=buttons,
        admin_page="updates",
    )


@app.route("/admin/profile")
@admin_required()
def admin_profile_page():
    adm = db.session.get(Admin, session["admin_id"])
    logs = AuditLog.query.order_by(desc(AuditLog.created_at)).limit(15).all()
    return render_template("admin/profile.html", adm=adm, logs=logs, admin_page="profile")


# ---------------------------------------------------------------------------
# Admin Action APIs
# ---------------------------------------------------------------------------
@app.route("/api/admin/update/save", methods=["POST"])
@admin_required()
def api_admin_update_save():
    d = request.get_json(silent=True) or {}
    enabled = "1" if str(d.get("update_enabled", "0")) in ("1", "true", "on") else "0"
    force = "1" if str(d.get("update_force", "0")) in ("1", "true", "on") else "0"
    version = (d.get("update_version") or "1.0").strip()[:32]
    title = (d.get("update_title") or "Update Available").strip()[:120]
    message = (d.get("update_message") or "").strip()[:1000]
    primary_url = (d.get("update_primary_url") or "").strip()[:255]
    push_now = str(d.get("push_now", "1")) in ("1", "true", "True")

    if primary_url and not _is_safe_http_url(primary_url):
        return jsonify({"ok": False, "error": "Update Now URL must start with https:// or http://"}), 400
    if not title:
        return jsonify({"ok": False, "error": "Update title is required."}), 400

    updates = {
        "update_enabled": enabled,
        "update_force": force,
        "update_version": version or "1.0",
        "update_title": title,
        "update_message": message,
        "update_primary_url": primary_url,
    }
    if push_now:
        rev_row = db.session.get(PlatformSetting, "update_revision")
        cur_rev = _safe_int(rev_row.value, 1) if rev_row else 1
        updates["update_revision"] = str((cur_rev or 1) + 1)

    for k, v in updates.items():
        row = db.session.get(PlatformSetting, k)
        if row:
            row.value = v
        else:
            db.session.add(PlatformSetting(key=k, value=v))

    log_audit(session["admin_id"], "update_notice_save", f"v{version} enabled={enabled} force={force} push={push_now}")
    db.session.commit()
    return jsonify({
        "ok": True,
        "revision": updates.get("update_revision", get_settings_dict().get("update_revision", "1")),
        "message": "Update pushed to players!" if (push_now and enabled == "1") else "Update settings saved!",
    })


@app.route("/api/admin/update/button/save", methods=["POST"])
@admin_required()
def api_admin_update_button_save():
    d = request.get_json(silent=True) or {}
    bid = _safe_int(d.get("id"), None)
    label = (d.get("label") or "").strip()[:60]
    url = (d.get("url") or "").strip()[:255]
    style = (d.get("style") or "primary").strip().lower()
    sort_order = _safe_int(d.get("sort_order"), 0)

    if not label:
        return jsonify({"ok": False, "error": "Button label is required."}), 400
    if not url or not _is_safe_http_url(url):
        return jsonify({"ok": False, "error": "Button URL must start with https:// or http://"}), 400
    if style not in VALID_BUTTON_STYLES:
        style = "primary"
    if sort_order is None or sort_order < 0:
        sort_order = 0

    if bid:
        btn = db.session.get(UpdateButton, bid)
        if not btn:
            return jsonify({"ok": False, "error": "Button not found."}), 404
    else:
        btn = UpdateButton(is_active=True)
        db.session.add(btn)

    btn.label = label
    btn.url = url
    btn.style = style
    btn.sort_order = sort_order
    log_audit(session["admin_id"], "update_button_save", f"{label} -> {url}")
    db.session.commit()
    return jsonify({"ok": True, "message": f"Button '{label}' saved!"})


@app.route("/api/admin/update/button/toggle", methods=["POST"])
@admin_required()
def api_admin_update_button_toggle():
    d = request.get_json(silent=True) or {}
    bid = _safe_int(d.get("id"), 0)
    btn = db.session.get(UpdateButton, bid) if bid else None
    if not btn:
        return jsonify({"ok": False, "error": "Button not found."}), 404
    btn.is_active = not btn.is_active
    log_audit(session["admin_id"], "update_button_toggle", f"Button #{bid} active={btn.is_active}")
    db.session.commit()
    return jsonify({"ok": True, "message": f"Button {'enabled' if btn.is_active else 'hidden'}."})


@app.route("/api/admin/update/button/delete", methods=["POST"])
@admin_required()
def api_admin_update_button_delete():
    d = request.get_json(silent=True) or {}
    bid = _safe_int(d.get("id"), 0)
    btn = db.session.get(UpdateButton, bid) if bid else None
    if not btn:
        return jsonify({"ok": False, "error": "Button not found."}), 404
    label = btn.label
    db.session.delete(btn)
    log_audit(session["admin_id"], "update_button_delete", f"Deleted button #{bid}: {label}")
    db.session.commit()
    return jsonify({"ok": True, "message": f"Button '{label}' deleted."})


@app.route("/api/admin/user/toggle", methods=["POST"])
@admin_required()
def api_admin_user_toggle():
    d = request.get_json(silent=True) or {}
    uid = _safe_int(d.get("user_id"), 0)
    u = db.session.get(User, uid) if uid else None
    if not u:
        return jsonify({"ok": False, "error": "User not found"}), 404
    u.is_active_user = not u.is_active_user
    log_audit(session["admin_id"], "user_toggle", f"User #{u.id} active={u.is_active_user}")
    db.session.commit()
    return jsonify({"ok": True, "message": f"User {'reactivated' if u.is_active_user else 'suspended'}."})


def _bump_tour_alert(tid, action="new"):
    val = json.dumps({"id": int(tid), "action": action, "rev": str(int(time.time() * 1000))})
    row = PlatformSetting.query.filter_by(key="last_tour_alert").first()
    if row:
        row.value = val
    else:
        db.session.add(PlatformSetting(key="last_tour_alert", value=val))


@app.route("/api/admin/tournament/save", methods=["POST"])
@admin_required()

def api_admin_tournament_save():
    try:
        d = request.get_json(silent=True) or {}
        tid = _safe_int(d.get("id"), None)
        if tid:
            t = db.session.get(Tournament, tid)
            if not t:
                return jsonify({"ok": False, "error": "Tournament not found"}), 404
        else:
            t = Tournament()
            db.session.add(t)

        title = (d.get("title") or "").strip()
        if not title:
            return jsonify({"ok": False, "error": "Tournament title is required."}), 400
        prize_pool = _safe_int(d.get("prize_pool"), 0)
        entry_fee = _safe_int(d.get("entry_fee"), 0)
        per_kill_reward = _safe_int(d.get("per_kill_reward"), 0)
        total_slots = _safe_int(d.get("total_slots"), 48)
        status = (d.get("status") or "Active").strip()

        if prize_pool is None or prize_pool < 0 or entry_fee is None or entry_fee < 0:
            return jsonify({"ok": False, "error": "Entry fee and prize pool must be valid non-negative numbers."}), 400
        if per_kill_reward is None or per_kill_reward < 0:
            return jsonify({"ok": False, "error": "Per-kill reward must be a valid non-negative ₹ amount."}), 400
        if total_slots is None or total_slots < 2:
            return jsonify({"ok": False, "error": "Total slots must be at least 2."}), 400
        if tid and total_slots < (t.joined_count or 0):
            return jsonify({"ok": False, "error": f"Slots cannot be less than joined players ({t.joined_count})."}), 400
        if status not in VALID_TOUR_STATUSES:
            return jsonify({"ok": False, "error": "Invalid tournament status."}), 400

        old_rid = (t.room_id or "").strip()
        old_rpass = (t.room_password or "").strip()

        t.title = title[:140]
        t.game = (d.get("game") or "Free Fire").strip()[:40]
        t.mode = (d.get("mode") or "Solo").strip()[:30]
        t.map_name = (d.get("map_name") or "Bermuda").strip()[:60]
        if "banner_url" in d:
            t.banner_url = (d.get("banner_url") or "").strip()[:300]
        t.start_datetime = _normalize_datetime_str(d.get("start_datetime")) or datetime.now().strftime("%Y-%m-%d 20:00")
        t.prize_pool = prize_pool
        t.entry_fee = entry_fee
        t.per_kill_reward = per_kill_reward
        t.total_slots = total_slots
        if "room_id" in d:
            t.room_id = (d.get("room_id") or "").strip()[:60]
        if "room_password" in d:
            t.room_password = (d.get("room_password") or "").strip()[:60]
        if "rules" in d and (d.get("rules") or "").strip():
            t.rules = (d.get("rules") or "").strip()
        t.status = status
        db.session.flush()
        if "prize_pool_note" in d:
            note_val = (d.get("prize_pool_note") or "").strip()[:300]
            note_key = f"tour_prize_note_{t.id}"
            nrow = db.session.get(PlatformSetting, note_key)
            if nrow:
                nrow.value = note_val
            elif note_val:
                db.session.add(PlatformSetting(key=note_key, value=note_val))

        db.session.flush()

        room_pushed = False
        notified_count = 0
        new_rid = (t.room_id or "").strip()
        new_rpass = (t.room_password or "").strip()
        if new_rid and (new_rid != old_rid or new_rpass != old_rpass):
            t.room_version = int(t.room_version or 0) + 1
            room_pushed = True
            joined_players = TournamentParticipant.query.filter_by(tournament_id=t.id).all()
            for p in joined_players:
                db.session.add(Notification(
                    user_id=p.user_id,
                    title=f"Room ID Ready: {t.title[:80]}",
                    message=f"Room ID: {new_rid} | Password: {new_rpass or 'No Password'}",
                ))
                notified_count += 1

        log_audit(session["admin_id"], "tournament_save", f"Saved '{t.title}' (per_kill=₹{per_kill_reward}, room_pushed={room_pushed})")
        db.session.flush()
        _bump_tour_alert(t.id, 'updated' if tid else 'new')
        db.session.commit()
        msg = f"Tournament saved! Room ID & Password alert sent to {notified_count} joined player(s)." if room_pushed else "Tournament saved successfully!"
        add_acc_id = (d.get("add_account_id") or "").strip()
        add_uid = (d.get("add_game_uid") or "").strip()[:40]
        add_name = (d.get("add_game_name") or "").strip()[:80]
        if add_acc_id or add_uid or add_name:
            target_user = None
            if add_acc_id:
                target_user = User.query.filter_by(account_code=add_acc_id).first()
                if not target_user and add_acc_id.isdigit():
                    target_user = db.session.get(User, int(add_acc_id))
            if not target_user and add_uid:
                target_user = User.query.filter_by(game_uid=add_uid).first()
            if not target_user:
                db.session.rollback()
                return jsonify({"ok": False, "error": "Account ID / Game UID not found. Player must have an account first."}), 404
            final_uid = add_uid or (target_user.game_uid or "")
            final_name = add_name or (target_user.game_name or target_user.full_name or "Player")
            if final_uid and not final_uid.isdigit():
                db.session.rollback()
                return jsonify({"ok": False, "error": "Player Game UID must contain numbers only."}), 400
            existing_p = TournamentParticipant.query.filter_by(tournament_id=t.id, user_id=target_user.id).first()
            if existing_p:
                existing_p.game_uid = final_uid or existing_p.game_uid
                existing_p.game_name = final_name or existing_p.game_name
                msg += f" Updated player {final_name}."
            else:
                if (t.joined_count or 0) >= (t.total_slots or 0):
                    db.session.rollback()
                    return jsonify({"ok": False, "error": "Tournament slots are full. Increase Slots first."}), 400
                db.session.add(TournamentParticipant(
                    tournament_id=t.id,
                    user_id=target_user.id,
                    game_uid=final_uid,
                    game_name=final_name,
                    entry_paid=0,
                    status="joined",
                ))
                t.joined_count = int(t.joined_count or 0) + 1
                db.session.add(Notification(
                    user_id=target_user.id,
                    title="Added to Tournament",
                    message=f"Admin added you to {t.title} ({final_name} · UID {final_uid}).",
                ))
                msg += f" Added player {final_name} (ID: {target_user.account_code})."
            db.session.commit()
        return jsonify({"ok": True, "room_pushed": room_pushed, "notified_count": notified_count, "message": msg})
    except Exception as e:
        db.session.rollback()
        app.logger.exception('api_admin_tournament_save failed')
        return jsonify({'ok': False, 'error': f'Save error: {type(e).__name__}: {e}'}), 500


@app.route("/api/admin/tournament/delete", methods=["POST"])
@admin_required()
def api_admin_tournament_delete():
    d = request.get_json(silent=True) or {}
    tid = _safe_int(d.get("id"), 0)
    t = db.session.get(Tournament, tid) if tid else None
    if not t:
        return jsonify({"ok": False, "error": "Tournament not found."}), 404
    db.session.delete(t)
    log_audit(session["admin_id"], "tournament_delete", f"Deleted tournament #{tid}")
    db.session.commit()
    return jsonify({"ok": True, "message": "Tournament deleted."})


@app.route("/api/admin/claim/action", methods=["POST"])
@admin_required()
def api_admin_claim_action():
    d = request.get_json(silent=True) or {}
    cid = _safe_int(d.get("id"), 0)
    action = (d.get("action") or "").strip()
    admin_note = (d.get("admin_note") or "").strip()[:255]
    if action not in ("approved", "rejected"):
        return jsonify({"ok": False, "error": "Invalid action."}), 400
    claim = db.session.get(PrizeClaim, cid) if cid else None
    if not claim or claim.status != "pending":
        return jsonify({"ok": False, "error": "Pending prize claim not found."}), 404

    approved_amount = _safe_int(d.get("approved_amount"), claim.suggested_amount) if action == "approved" else 0
    if approved_amount is None or approved_amount < 0:
        return jsonify({"ok": False, "error": "Enter a valid non-negative prize amount (₹)."}), 400

    updated = db.session.query(PrizeClaim).filter(
        PrizeClaim.id == claim.id,
        PrizeClaim.status == "pending",
    ).update({
        PrizeClaim.status: action,
        PrizeClaim.approved_amount: approved_amount,
        PrizeClaim.admin_note: admin_note,
        PrizeClaim.updated_at: datetime.utcnow(),
    }, synchronize_session=False)
    if updated != 1:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Prize claim was already processed."}), 409

    t_title = claim.tournament.title if claim.tournament else f"Match #{claim.tournament_id}"
    if action == "approved":
        if approved_amount > 0:
            adjust_wallet(claim.user_id, approved_amount, "Winning", f"Prize Claim Approved: {t_title}")
        existing_res = MatchResult.query.filter_by(tournament_id=claim.tournament_id, user_id=claim.user_id).first()
        if not existing_res:
            db.session.add(MatchResult(
                tournament_id=claim.tournament_id,
                user_id=claim.user_id,
                rank_pos=claim.rank_pos,
                kills=claim.kills,
                points=max(1, claim.kills * 2 + (12 if claim.rank_pos == 1 else max(0, 10 - claim.rank_pos))),
                reward_amount=approved_amount,
            ))
        db.session.add(Notification(
            user_id=claim.user_id,
            title="Prize Claim Approved",
            message=f"₹{approved_amount} has been credited to your wallet for {t_title}." + (f" Note: {admin_note}" if admin_note else ""),
        ))
    else:
        db.session.add(Notification(
            user_id=claim.user_id,
            title="Prize Claim Rejected",
            message=f"Your claim for {t_title} was rejected." + (f" Reason: {admin_note}" if admin_note else ""),
        ))

    log_audit(session["admin_id"], "prize_claim_action", f"Claim #{claim.id} -> {action} (₹{approved_amount})")
    db.session.commit()
    return jsonify({"ok": True, "message": f"Prize claim {action}!" + (f" ₹{approved_amount} credited." if action == "approved" else "")})


@app.route("/api/admin/results/publish", methods=["POST"])
@admin_required()
def api_admin_results_publish():
    d = request.get_json(silent=True) or {}
    tid = _safe_int(d.get("tournament_id"), 0)
    uid = _safe_int(d.get("user_id"), 0)
    rank_pos = _safe_int(d.get("rank_pos"), 1)
    kills = _safe_int(d.get("kills"), 0)
    points = _safe_int(d.get("points"), 0)
    reward_amount = _safe_int(d.get("reward_amount"), 0)

    if not tid or not db.session.get(Tournament, tid):
        return jsonify({"ok": False, "error": "Select a valid tournament."}), 400
    if not uid or not db.session.get(User, uid):
        return jsonify({"ok": False, "error": "Select a valid player."}), 400
    if rank_pos is None or rank_pos < 1 or kills is None or kills < 0 or points is None or points < 0 or reward_amount is None or reward_amount < 0:
        return jsonify({"ok": False, "error": "Rank, kills, points, and prize must be valid numbers."}), 400
    if MatchResult.query.filter_by(tournament_id=tid, user_id=uid).first():
        return jsonify({"ok": False, "error": "Result already published for this player."}), 409

    db.session.add(MatchResult(
        tournament_id=tid, user_id=uid, rank_pos=rank_pos,
        kills=kills, points=points, reward_amount=reward_amount
    ))
    if reward_amount > 0:
        adjust_wallet(uid, reward_amount, "Winning", f"Match #{tid} Rank #{rank_pos} Winning")
        db.session.add(Notification(user_id=uid, title="Match Winning Credited", message=f"You ranked #{rank_pos} and won ₹{reward_amount}."))
    log_audit(session["admin_id"], "result_publish", f"T#{tid} U#{uid} Rank#{rank_pos} ₹{reward_amount}")
    db.session.commit()
    return jsonify({"ok": True, "message": "Result published and ₹ credited!"})


@app.route("/api/admin/wallet/adjust", methods=["POST"])
@admin_required()
def api_admin_wallet_adjust():
    d = request.get_json(silent=True) or {}
    uid = _safe_int(d.get("user_id"), 0)
    amount = _safe_int(d.get("amount"), None)
    note = (d.get("description") or "Admin Adjustment").strip()
    if not uid or not db.session.get(User, uid):
        return jsonify({"ok": False, "error": "Select a valid user."}), 400
    if amount is None or amount == 0:
        return jsonify({"ok": False, "error": "Enter a non-zero ₹ amount."}), 400
    try:
        currency = (d.get("currency") or "inr").strip().lower()
        if currency == "coin":
            new_coins = adjust_coins(uid, int(round(float(amount))))
            log_audit(session["admin_id"], "wallet_adjust", f"U#{uid} {int(round(float(amount))):+} Coins: {note}")
            db.session.commit()
            return jsonify({"ok": True, "coins": new_coins, "message": f"Coin Wallet updated! New balance: {new_coins} Coins"})
        _, bal = adjust_wallet(uid, amount, "Admin", note)
        log_audit(session["admin_id"], "wallet_adjust", f"U#{uid} ₹{amount:+}: {note}")
        db.session.commit()
        return jsonify({"ok": True, "message": f"Wallet updated! New balance: ₹{bal}"})
    except ValueError as ve:
        db.session.rollback()
        return jsonify({"ok": False, "error": str(ve)}), 400


@app.route("/api/admin/deposit/action", methods=["POST"])
@admin_required()
def api_admin_deposit_action():
    d = request.get_json(silent=True) or {}
    dep_id = _safe_int(d.get("id"), 0)
    action = (d.get("action") or "").strip()
    if action not in ("approved", "rejected"):
        return jsonify({"ok": False, "error": "Invalid action."}), 400
    dep = db.session.get(DepositRequest, dep_id) if dep_id else None
    if not dep or dep.status != "pending":
        return jsonify({"ok": False, "error": "Pending deposit not found."}), 404
    updated = db.session.query(DepositRequest).filter(
        DepositRequest.id == dep.id,
        DepositRequest.status == "pending"
    ).update({DepositRequest.status: action}, synchronize_session=False)
    if updated != 1:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Deposit already processed."}), 409
    if action == "approved":
        adjust_wallet(dep.user_id, dep.amount, "Deposit", f"UPI Deposit Approved ({dep.utr_number})")
        db.session.add(Notification(user_id=dep.user_id, title="Deposit Approved", message=f"₹{dep.amount} has been added to your wallet."))
    log_audit(session["admin_id"], "deposit_action", f"DEP#{dep.id} -> {action}")
    db.session.commit()
    return jsonify({"ok": True, "message": f"Deposit {action}!"})


@app.route("/api/admin/task/create", methods=["POST"])
@admin_required()
def api_admin_task_create():
    d = request.get_json(silent=True) or {}
    title = (d.get("title") or "").strip()
    action_url = (d.get("action_url") or "").strip()
    reward_amount = _safe_int(d.get("reward_amount"), 2)
    if not title:
        return jsonify({"ok": False, "error": "Task title is required."}), 400
    if not _is_safe_http_url(action_url):
        return jsonify({"ok": False, "error": "Task URL must start with https:// or http://"}), 400
    if reward_amount is None or reward_amount < 0:
        return jsonify({"ok": False, "error": "Reward must be a non-negative ₹ amount."}), 400
    db.session.add(Task(
        title=title[:140],
        description=(d.get("description") or "").strip()[:255],
        action_url=action_url[:255],
        reward_amount=reward_amount,
    ))
    log_audit(session["admin_id"], "task_create", title)
    db.session.commit()
    return jsonify({"ok": True, "message": "Task created!"})


@app.route("/api/admin/task/delete", methods=["POST"])
@admin_required()
def api_admin_task_delete():
    d = request.get_json(silent=True) or {}
    tid = _safe_int(d.get("id"), 0)
    t = db.session.get(Task, tid) if tid else None
    if not t:
        return jsonify({"ok": False, "error": "Task not found."}), 404
    db.session.delete(t)
    log_audit(session["admin_id"], "task_delete", f"Deleted task #{tid}")
    db.session.commit()
    return jsonify({"ok": True, "message": "Task deleted!"})


@app.route("/api/admin/ticket/reply", methods=["POST"])
@admin_required()
def api_admin_ticket_reply():
    d = request.get_json(silent=True) or {}
    tk_id = _safe_int(d.get("ticket_id"), 0)
    tk = db.session.get(SupportTicket, tk_id) if tk_id else None
    if not tk:
        return jsonify({"ok": False, "error": "Ticket not found."}), 404
    msg = (d.get("message") or "").strip()
    status = (d.get("status") or "answered").strip()
    if status not in VALID_TICKET_STATUSES:
        status = "answered"
    if msg:
        db.session.add(SupportReply(ticket_id=tk.id, sender_role="admin", message=msg))
        db.session.add(Notification(user_id=tk.user_id, title=f"Support Reply: {tk.subject[:60]}", message=msg[:200]))
    tk.status = status
    log_audit(session["admin_id"], "ticket_reply", f"Ticket #{tk.id} -> {tk.status}")
    db.session.commit()
    return jsonify({"ok": True, "message": "Reply saved!"})


def _push_fcm_broadcast(title, body):
    try:
        from fcm_helper import init_fcm
        from firebase_admin import messaging
        if not init_fcm():
            return
        db_path = Path(app.instance_path) / "tournament.db"
        if not db_path.exists():
            return
        con = sqlite3.connect(str(db_path))
        con.execute("CREATE TABLE IF NOT EXISTS push_tokens (id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT UNIQUE, updated_at TEXT)")
        tokens = [r[0] for r in con.execute("SELECT token FROM push_tokens").fetchall() if r[0]]
        con.close()
        for tok in tokens[:200]:
            try:
                messaging.send(messaging.Message(
                    notification=messaging.Notification(title=title, body=body),
                    token=tok,
                ))
            except Exception:
                pass
    except Exception:
        pass


@app.route("/api/admin/notifications/send", methods=["POST"])
@admin_required()
def api_admin_notif_send():
    d = request.get_json(silent=True) or {}
    title = (d.get("title") or "").strip()
    message = (d.get("message") or "").strip()
    if not title or not message:
        return jsonify({"ok": False, "error": "Title and message are required."}), 400
    uid_val = _safe_int(d.get("user_id"), None)
    if uid_val and not db.session.get(User, uid_val):
        return jsonify({"ok": False, "error": "Selected user not found."}), 404
    db.session.add(Notification(user_id=uid_val, title=title[:140], message=message))
    log_audit(session["admin_id"], "notification_send", title)
    db.session.commit()
    if uid_val is None and "_push_fcm_broadcast" in globals():
        try:
            _push_fcm_broadcast(title, message)
        except Exception:
            pass
    return jsonify({"ok": True, "message": "Notification sent!"})
@app.route("/api/admin/notifications/delete", methods=["POST"])
@admin_required()
def api_admin_notif_delete():
    d = request.get_json(silent=True) or {}
    nid = _safe_int(d.get("id"), 0)
    n = db.session.get(Notification, nid) if nid else None
    if not n:
        return jsonify({"ok": False, "error": "Notification not found."}), 404
    db.session.delete(n)
    log_audit(session["admin_id"], "notification_delete", f"Deleted notification #{nid}")
    db.session.commit()
    return jsonify({"ok": True, "message": "Notification deleted."})


@app.route("/api/admin/settings/save", methods=["POST"])
@admin_required(roles=("superadmin",))
def api_admin_settings_save():
    d = request.get_json(silent=True) or {}
    changed = []
    for k, v in d.items():
        if k not in ALLOWED_SETTING_KEYS:
            continue
        val = str(v) if v is not None else ""
        if k in SECRET_SETTING_KEYS and val.strip() == "":
            continue
        if k in INT_SETTING_KEYS:
            parsed = _safe_int(val, None)
            if parsed is None or parsed < 0:
                return jsonify({"ok": False, "error": f"{k} must be a non-negative integer."}), 400
            val = str(parsed)
        if k in FLOAT_SETTING_KEYS:
            parsed = _safe_float(val, None)
            if parsed is None or parsed < 0:
                return jsonify({"ok": False, "error": f"{k} must be a valid non-negative amount."}), 400
            val = f"{parsed:g}"
        if k in URL_SETTING_KEYS and val.strip() and not _is_safe_http_url(val, allow_relative=(k in ("logo_url", "loader_logo_url"))):
            return jsonify({"ok": False, "error": f"Invalid URL in {k}."}), 400
        if k in {"theme_primary", "theme_secondary", "theme_background", "theme_surface"}:
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", val.strip()):
                return jsonify({"ok": False, "error": f"{k} must be a valid 6-digit hex color."}), 400
            val = val.strip().upper()

        row = db.session.get(PlatformSetting, k)
        if row:
            row.value = val
        else:
            db.session.add(PlatformSetting(key=k, value=val))
        changed.append(k if k not in SECRET_SETTING_KEYS else f"{k}(rotated)")
    log_audit(session["admin_id"], "settings_update", f"Updated: {', '.join(changed)}")
    db.session.commit()
    return jsonify({"ok": True, "message": "Settings saved successfully!"})


@app.route("/api/admin/profile/password", methods=["POST"])
@admin_required()
def api_admin_password():
    d = request.get_json(silent=True) or {}
    adm = db.session.get(Admin, session["admin_id"])
    if not adm or not check_password_hash(adm.password_hash, d.get("current_password", "")):
        return jsonify({"ok": False, "error": "Current password incorrect."}), 400
    if len(d.get("new_password", "")) < 8:
        return jsonify({"ok": False, "error": "New password must be at least 8 characters."}), 400
    adm.password_hash = generate_password_hash(d["new_password"])
    log_audit(adm.id, "admin_password_change", "Admin updated password")
    db.session.commit()
    return jsonify({"ok": True, "message": "Admin password updated!"})




def get_famgateway_config():
    s = get_settings_dict()
    return {
        "url": (s.get("famgateway_url") or app.config.get("FAMGATEWAY_URL") or "https://famgateway.in/").strip(),
        "key": (s.get("famgateway_key") or app.config.get("FAMGATEWAY_KEY") or "fam_2521ca7dab355e4ee70679c8e2bd94cca4e4ec17").strip(),
    }




@app.route("/api/payment/create", methods=["POST"])
@login_required
@rate_limit(10, 60)
def api_payment_create():
    try:
        d = request.get_json(silent=True) or request.form or {}
        amount = _safe_int(d.get("amount"), None)
        if amount is None or amount <= 0:
            return jsonify({"ok": False, "error": "Enter a valid amount."}), 400

        fg = get_famgateway_config()
        url = (fg["url"] or "https://famgateway.in/api/create-order").strip()
        if url.rstrip("/") == "https://famgateway.in":
            url = "https://famgateway.in/api/create-order"
        if not fg["key"]:
            return jsonify({"ok": False, "error": "FAMGATEWAY_KEY is not configured."}), 503
        if not _is_safe_http_url(url, require_https=True):
            return jsonify({"ok": False, "error": "FAMGATEWAY_URL must start with https://"}), 503

        local_order_id = make_ref("ORD")
        payload = {
            "api_key": fg["key"],
            "amount": float(amount),
            "customer_name": current_user.full_name,
            "customer_email": current_user.email,
            "customer_phone": current_user.mobile_number or "",
        }
        host_only = (request.host or "").split(":")[0].lower()
        is_local = host_only in ("127.0.0.1", "localhost", "0.0.0.0") or host_only.startswith(("192.168.", "10.", "172."))
        if not is_local:
            payload["redirect_url"] = url_for("payment_return_page", _external=True)
            payload["webhook_url"] = url_for("api_payment_webhook", _external=True)
        safe_log_payload = {k: v for k, v in payload.items() if k != "api_key"}
        order = PaymentOrder(
            order_id=local_order_id,
            user_id=current_user.id,
            gateway="famgateway",
            amount=amount,
            status="pending",
            raw_request=json.dumps(safe_log_payload),
        )
        db.session.add(order)
        db.session.commit()

        resp = requests.post(
            url,
            json=payload,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "X-Api-Key": fg["key"],
                "Authorization": f"Bearer {fg['key']}",
            },
            timeout=15,
        )
        raw_text = resp.text or ""
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "text/html" in ctype or raw_text.lstrip()[:100].lower().startswith(("<!doctype html", "<html")):
            order.status = "failed"
            order.raw_response = f"HTTP {resp.status_code} | HTML response"
            db.session.commit()
            return jsonify({"ok": False, "error": "FAMGATEWAY_URL returned HTML instead of JSON."}), 502

        data = resp.json() if "json" in ctype or raw_text.lstrip().startswith("{") else {}
        node_data = data.get("data") if isinstance(data.get("data"), dict) else data
        fg_order_id = str(node_data.get("order_id") or "").strip()
        checkout_url = str(node_data.get("checkout_url") or node_data.get("payment_url") or "").strip()
        upi_intent = str(node_data.get("upi_intent") or "").strip()
        qr_url = str(node_data.get("qr_url") or "").strip()

        if resp.status_code not in (200, 201) or data.get("status") not in ("success", True, None) or (
            not checkout_url.startswith("https://") and not upi_intent.startswith("upi://")
        ):
            order.status = "failed"
            order.raw_response = raw_text[:2000]
            db.session.commit()
            err_msg = data.get("message") or data.get("error") or f"Gateway error (HTTP {resp.status_code})."
            return jsonify({"ok": False, "error": str(err_msg)}), 502

        if fg_order_id:
            order.gateway_txn_id = fg_order_id
        order.payment_url = checkout_url or upi_intent
        order.raw_response = raw_text[:2000]
        db.session.commit()
        return jsonify({
            "ok": True,
            "order_id": fg_order_id or local_order_id,
            "payment_url": checkout_url,
            "checkout_url": checkout_url,
            "upi_intent": upi_intent,
            "qr_url": qr_url,
            "message": "Payment order created.",
        })
    except requests.RequestException:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Unable to reach FamGateway right now."}), 502
    except Exception as e:
        db.session.rollback()
        app.logger.exception("api_payment_create failed")
        return jsonify({"ok": False, "error": f"Gateway error: {type(e).__name__}"}), 500


@app.route("/api/payment/webhook", methods=["POST"])
def api_payment_webhook():
    raw_body = request.get_data()
    sig = (
        request.headers.get("X-FamGateway-Signature")
        or request.headers.get("X-Signature")
        or request.headers.get("X-Webhook-Signature")
        or ""
    ).strip()
    fg = get_famgateway_config()
    if not fg["key"]:
        return jsonify({"ok": False, "error": "FAMGATEWAY_KEY not configured"}), 503
    expected = hmac.new(fg["key"].encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if not sig or not hmac.compare_digest(sig, expected):
        return jsonify({"ok": False, "error": "Invalid webhook signature"}), 401

    payload = request.get_json(silent=True) or {}
    node = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    fg_order_id = str(node.get("order_id") or payload.get("order_id") or "").strip()
    status = str(node.get("status") or payload.get("status") or "").strip().lower()
    event = str(payload.get("event") or "").strip().lower()
    paid_amount = node.get("amount") if node.get("amount") is not None else payload.get("amount")

    order = (
        PaymentOrder.query.filter_by(gateway_txn_id=fg_order_id).first()
        or PaymentOrder.query.filter_by(order_id=fg_order_id).first()
    )
    if not order:
        return jsonify({"ok": False, "error": "Order not found"}), 404
    if order.credited:
        return jsonify({"ok": True, "outcome": "already_paid"}), 200
    if event == "payment.success" or status in ("paid", "success", "completed"):
        try:
            if abs(float(paid_amount) - float(order.amount)) > 0.01:
                order.status = "amount_mismatch"
                db.session.commit()
                return jsonify({"ok": False, "error": "amount_mismatch"}), 400
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "invalid_amount"}), 400
        order.status = "paid"
        order.credited = True
        order.callback_payload = json.dumps(payload)[:2000]
        utr = str(node.get("utr") or payload.get("utr") or "").strip()
        desc = f"FamGateway ({fg_order_id})" + (f" UTR:{utr}" if utr else "")
        adjust_wallet(order.user_id, order.amount, "Deposit", desc)
        db.session.commit()
        return jsonify({"ok": True, "outcome": "credited"}), 200
    return jsonify({"ok": True, "outcome": "ignored"}), 200



@app.route("/api/payment/status/<order_id>", methods=["GET"])
@login_required
def api_payment_status(order_id):
    order = (
        PaymentOrder.query.filter_by(gateway_txn_id=order_id, user_id=current_user.id).first()
        or PaymentOrder.query.filter_by(order_id=order_id, user_id=current_user.id).first()
    )
    if not order:
        return jsonify({"ok": False, "error": "Order not found"}), 404
    if order.credited or order.status == "paid":
        w = Wallet.query.filter_by(user_id=current_user.id).first()
        return jsonify({"ok": True, "status": "success", "balance": w.balance if w else 0})

    fg_id = order.gateway_txn_id or order.order_id
    try:
        r = requests.get(
            "https://famgateway.in/api/checkout-status.php",
            params={"order_id": fg_id},
            timeout=10,
        )
        data = r.json() if "json" in (r.headers.get("Content-Type") or "").lower() or r.text.lstrip().startswith("{") else {}
        st = str(data.get("status") or "").strip().lower()
        if st in ("success", "paid", "completed"):
            if not order.credited:
                order.status = "paid"
                order.credited = True
                utr = str(data.get("utr") or "").strip()
                desc = f"FamGateway ({fg_id})" + (f" UTR:{utr}" if utr else "")
                _, new_bal = adjust_wallet(order.user_id, order.amount, "Deposit", desc)
                db.session.commit()
                return jsonify({"ok": True, "status": "success", "utr": utr, "balance": new_bal})
        if st == "expired":
            order.status = "expired"
            db.session.commit()
            return jsonify({"ok": True, "status": "expired"})
    except Exception:
        pass
    return jsonify({"ok": True, "status": "pending"})



@app.route("/api/admin/tournament/upload-banner", methods=["POST"])
@admin_required()
def api_admin_tournament_upload_banner():
    f = request.files.get("banner")
    if not f or not f.filename:
        return jsonify({"ok": False, "error": "Please select a banner image."}), 400
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        return jsonify({"ok": False, "error": "Only PNG, JPG, WEBP, GIF images are allowed."}), 400
    folder = os.path.join("static", "uploads", "banners")
    os.makedirs(folder, exist_ok=True)
    fname = f"banner_{uuid.uuid4().hex[:12]}{ext}"
    f.save(os.path.join(folder, fname))
    return jsonify({"ok": True, "banner_url": f"/static/uploads/banners/{fname}", "message": "Banner uploaded!"})



@app.route("/api/admin/settings/upload-branding", methods=["POST"])
@admin_required()
def api_admin_upload_branding():
    f = request.files.get("image")
    kind = (request.form.get("kind") or "logo").strip().lower()
    if kind not in ("logo", "loader"):
        kind = "logo"
    if not f or not f.filename:
        return jsonify({"ok": False, "error": "Please select an image."}), 400
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"):
        return jsonify({"ok": False, "error": "Only PNG, JPG, WEBP, GIF, SVG allowed."}), 400
    folder = os.path.join("static", "uploads", "branding")
    os.makedirs(folder, exist_ok=True)
    fname = f"{kind}_{uuid.uuid4().hex[:10]}{ext}"
    f.save(os.path.join(folder, fname))
    return jsonify({"ok": True, "url": f"/static/uploads/branding/{fname}", "message": "Photo uploaded!"})



def adjust_coins(user_id, delta):
    w = Wallet.query.filter_by(user_id=user_id).first()
    if not w:
        w = Wallet(user_id=user_id, balance=0, coins=0)
        db.session.add(w)
        db.session.flush()
    w.coins = max(0, int(w.coins or 0) + int(delta))
    return w.coins


@app.route("/api/coins/exchange", methods=["POST"])
@login_required
@rate_limit(15, 60)
def api_coins_exchange():
    cfg = get_settings_dict()
    if cfg.get("coin_exchange_enabled", "1") != "1":
        return jsonify({"ok": False, "error": "Coin exchange is currently disabled by Admin."}), 403
    rate = _safe_int(cfg.get("coins_per_rupee"), 100) or 100
    if rate < 1:
        rate = 100
    d = request.get_json(silent=True) or request.form or {}
    coins_req = _safe_int(d.get("coins"), 0)
    if not coins_req or coins_req < rate:
        return jsonify({"ok": False, "error": f"Minimum {rate} Coins required to exchange."}), 400

    w = Wallet.query.filter_by(user_id=current_user.id).first()
    cur_coins = int(w.coins or 0) if w else 0
    if coins_req > cur_coins:
        return jsonify({"ok": False, "error": f"Not enough coins. You have {cur_coins} Coins."}), 400

    inr_gain = round(coins_req / rate, 2)
    if inr_gain <= 0:
        return jsonify({"ok": False, "error": "Exchange amount is too small."}), 400

    w.coins = cur_coins - coins_req
    _, new_bal = adjust_wallet(current_user.id, inr_gain, "Exchange", f"Exchanged {coins_req} Coins -> ₹{inr_gain:.2f}")
    db.session.commit()
    return jsonify({
        "ok": True,
        "coins": w.coins,
        "balance": new_bal,
        "message": f"Exchanged {coins_req} Coins for ₹{inr_gain:.2f}!",
    })



def _generate_account_code():
    for _ in range(50):
        code = str(random.randint(10000000, 99999999))
        if not User.query.filter_by(account_code=code).first():
            return code
    return str(int(time.time()))[-8:]


@app.route("/admin/find-id")
@admin_required()
def admin_find_id_page():
    q = (request.args.get("id") or "").strip()
    user = None
    wallet_obj = None
    joins = []
    txns = []
    error = ""
    if q:
        user = User.query.filter_by(account_code=q).first()
        if not user and q.isdigit():
            user = db.session.get(User, int(q))
        if user:
            wallet_obj = Wallet.query.filter_by(user_id=user.id).first()
            joins = TournamentParticipant.query.filter_by(user_id=user.id).order_by(desc(TournamentParticipant.id)).limit(20).all()
            txns = WalletTransaction.query.filter_by(user_id=user.id).order_by(desc(WalletTransaction.id)).limit(20).all()
        else:
            error = f"No player found with Account ID: {q}"
    found_phone = (getattr(user, "phone", None) or getattr(user, "phone_number", None) or getattr(user, "mobile", None) or "").strip() if user else ""
    return render_template(
        "admin/find_id.html",
        found_phone=found_phone,
        admin_page="find_id",
        q=q,
        found_user=user,
        found_wallet=wallet_obj,
        joins=joins,
        txns=txns,
        error=error,
    )



@app.route("/api/admin/rewards/save", methods=["POST"])
@admin_required()
def api_admin_rewards_save():
    d = request.get_json(silent=True) or request.form or {}
    rid = _safe_int(d.get("id"), None)
    if rid:
        r = db.session.get(Reward, rid)
        if not r:
            return jsonify({"ok": False, "error": "Reward offer not found."}), 404
    else:
        r = Reward()
        db.session.add(r)

    title = (d.get("title") or "").strip()[:120]
    if not title:
        return jsonify({"ok": False, "error": "Offer title is required."}), 400
    amt = _safe_int(d.get("amount"), 0)
    if amt is None or amt < 1:
        return jsonify({"ok": False, "error": "Amount must be at least 1."}), 400

    r.title = title
    if hasattr(r, "description"):
        r.description = (d.get("description") or "One-time free reward claim.").strip()[:255]
    r.amount = amt
    if hasattr(r, "reward_type"):
        rtype = (d.get("reward_type") or "coin").strip().lower()
        r.reward_type = rtype if rtype in ("coin", "inr") else "coin"
    if hasattr(r, "is_active"):
        r.is_active = str(d.get("is_active", "1")) in ("1", "true", "True", "on")

    db.session.commit()
    return jsonify({"ok": True, "message": "Free reward offer saved!"})


@app.route("/api/admin/rewards/delete", methods=["POST"])
@admin_required()
def api_admin_rewards_delete():
    d = request.get_json(silent=True) or request.form or {}
    rid = _safe_int(d.get("id"), None)
    r = db.session.get(Reward, rid) if rid else None
    if not r:
        return jsonify({"ok": False, "error": "Reward offer not found."}), 404
    db.session.delete(r)
    db.session.commit()
    return jsonify({"ok": True, "message": "Reward offer deleted!"})



@app.route("/admin/leaderboard")
@admin_required()
def admin_leaderboard_page():
    rows = LeaderboardEntry.query.order_by(desc(LeaderboardEntry.prize_won), desc(LeaderboardEntry.kills), desc(LeaderboardEntry.wins)).all()
    return render_template("admin/leaderboard.html", admin_page="leaderboard", entries=rows)


@app.route("/api/admin/leaderboard/save", methods=["POST"])
@admin_required()
def api_admin_leaderboard_save():
    d = request.get_json(silent=True) or request.form or {}
    lid = _safe_int(d.get("id"), None)
    if lid:
        row = db.session.get(LeaderboardEntry, lid)
        if not row:
            return jsonify({"ok": False, "error": "Leaderboard entry not found."}), 404
    else:
        row = LeaderboardEntry()
        db.session.add(row)

    name = (d.get("player_name") or "").strip()[:120]
    if not name:
        return jsonify({"ok": False, "error": "Player name is required."}), 400

    row.player_name = name
    row.game_uid = (d.get("game_uid") or "").strip()[:60]
    row.matches_played = max(0, _safe_int(d.get("matches_played"), 0) or 0)
    row.wins = max(0, _safe_int(d.get("wins"), 0) or 0)
    row.kills = max(0, _safe_int(d.get("kills"), 0) or 0)
    try:
        row.prize_won = max(0.0, round(float(d.get("prize_won") or 0), 2))
    except (TypeError, ValueError):
        row.prize_won = 0.0

    db.session.commit()
    return jsonify({"ok": True, "message": "Leaderboard updated!"})


@app.route("/api/admin/leaderboard/delete", methods=["POST"])
@admin_required()
def api_admin_leaderboard_delete():
    d = request.get_json(silent=True) or request.form or {}
    lid = _safe_int(d.get("id"), None)
    row = db.session.get(LeaderboardEntry, lid) if lid else None
    if not row:
        return jsonify({"ok": False, "error": "Entry not found."}), 404
    db.session.delete(row)
    db.session.commit()
    return jsonify({"ok": True, "message": "Leaderboard entry deleted!"})



@app.route("/api/admin/user/phone", methods=["POST"])
@admin_required()
def api_admin_user_phone():
    d = request.get_json(silent=True) or request.form or {}
    uid = _safe_int(d.get("user_id"), None)
    phone = (d.get("phone") or "").strip()[:30]
    u = db.session.get(User, uid) if uid else None
    if not u:
        return jsonify({"ok": False, "error": "User not found."}), 404
    u.phone = phone
    db.session.commit()
    return jsonify({"ok": True, "message": "Phone number updated!"})



def _resolve_user_phone(user):
    if not user:
        return ""
    for attr in ("phone", "mobile_number", "phone_number", "mobile"):
        val = (getattr(user, attr, None) or "").strip()
        if val:
            return val
    return ""



@app.route("/admin/onboarding")
@admin_required()
def admin_onboarding_page():
    con = sqlite3.connect(os.path.join(app.instance_path, "tournament.db"))
    con.row_factory = sqlite3.Row
    steps = [dict(r) for r in con.execute("SELECT * FROM onboarding_steps ORDER BY sort_order ASC, id ASC").fetchall()]
    con.close()
    cfg = get_settings_dict()
    return render_template("admin/onboarding.html", admin_page="onboarding", steps=steps, cfg=cfg)


@app.route("/api/admin/onboarding/save", methods=["POST"])
@admin_required()
def api_admin_onboarding_save():
    d = request.get_json(silent=True) or request.form or {}
    sid = _safe_int(d.get("id"), None)
    title = (d.get("title") or "").strip()[:140]
    if not title:
        return jsonify({"ok": False, "error": "Title is required."}), 400
    step_key = (d.get("step_key") or "custom").strip().lower()[:40]
    badge = (d.get("badge") or "STEP").strip()[:80]
    desc = (d.get("description") or "").strip()[:300]
    btn_label = (d.get("button_label") or "Open").strip()[:100]
    btn_url = (d.get("button_url") or "").strip()[:300]
    btn_style = (d.get("button_style") or "neon").strip().lower()
    if btn_style not in ("neon", "tg", "wa", "ghost"):
        btn_style = "neon"
    sort_order = _safe_int(d.get("sort_order"), 1) or 1
    is_active = 1 if str(d.get("is_active", "1")) in ("1", "true", "True", "on") else 0

    db_path = os.path.join(app.instance_path, "tournament.db")
    con = sqlite3.connect(db_path)
    if sid:
        con.execute(
            """UPDATE onboarding_steps
               SET step_key=?, badge=?, title=?, description=?, button_label=?, button_url=?, button_style=?, sort_order=?, is_active=?
               WHERE id=?""",
            (step_key, badge, title, desc, btn_label, btn_url, btn_style, sort_order, is_active, sid),
        )
    else:
        con.execute(
            """INSERT INTO onboarding_steps
               (step_key, badge, title, description, button_label, button_url, button_style, sort_order, is_active)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (step_key, badge, title, desc, btn_label, btn_url, btn_style, sort_order, is_active),
        )
    con.commit()
    con.close()
    cooldown_raw = d.get("onboarding_cooldown_days")
    if cooldown_raw is not None and str(cooldown_raw).strip() != "":
        try:
            cd_val = str(max(0, int(float(cooldown_raw))))
            row = db.session.get(PlatformSetting, "onboarding_cooldown_days")
            if row:
                row.value = cd_val
            else:
                db.session.add(PlatformSetting(key="onboarding_cooldown_days", value=cd_val))
            db.session.commit()
        except Exception:
            pass
    return jsonify({"ok": True, "message": "Onboarding step & cooldown saved!"})


@app.route("/api/admin/onboarding/delete", methods=["POST"])
@admin_required()
def api_admin_onboarding_delete():
    d = request.get_json(silent=True) or request.form or {}
    sid = _safe_int(d.get("id"), None)
    if not sid:
        return jsonify({"ok": False, "error": "Invalid step ID."}), 400
    db_path = os.path.join(app.instance_path, "tournament.db")
    con = sqlite3.connect(db_path)
    con.execute("DELETE FROM onboarding_steps WHERE id=?", (sid,))
    con.commit()
    con.close()
    return jsonify({"ok": True, "message": "Step deleted!"})


@app.route("/api/onboarding/steps")
def api_onboarding_steps():
    db_path = os.path.join(app.instance_path, "tournament.db")
    os.makedirs(app.instance_path, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    con.execute("""
        CREATE TABLE IF NOT EXISTS onboarding_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            step_key TEXT DEFAULT 'custom',
            badge TEXT DEFAULT 'STEP',
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            button_label TEXT DEFAULT 'Open',
            button_url TEXT DEFAULT '',
            button_style TEXT DEFAULT 'neon',
            sort_order INTEGER DEFAULT 1,
            is_active INTEGER DEFAULT 1
        )
    """)
    rows = [dict(r) for r in con.execute("SELECT * FROM onboarding_steps WHERE is_active=1 ORDER BY sort_order ASC, id ASC").fetchall()]
    con.close()
    cfg = get_settings_dict()
    for r in rows:
        if r["step_key"] == "telegram" and not r["button_url"]:
            r["button_url"] = cfg.get("telegram_url") or "https://t.me/Zx_OM_FF_07"
        if r["step_key"] == "whatsapp" and not r["button_url"]:
            r["button_url"] = cfg.get("whatsapp_url") or "https://wa.me/19289142507"
    return jsonify({"ok": True, "steps": rows})



# ======================== REFERRAL SYSTEM ROUTES ========================

@app.route("/refer")
@app.route("/referral")
@login_required
def referral_page():
    code = _ensure_user_referral_code(current_user, force_regen=(getattr(current_user, 'referral_code', '') or '').startswith('ZX'))
    cfg = _get_referral_settings()
    base_url = cfg["base_url"] or request.host_url.rstrip("/")
    ref_link = f"{base_url}/register?ref={code}"
    share_message = (
        cfg["share_text"]
        .replace("{code}", code)
        .replace("{coins}", str(cfg["new_user_coins"]))
        .replace("{link}", ref_link)
    )
    my_referrals = ReferralRecord.query.filter_by(referrer_id=current_user.id).order_by(ReferralRecord.created_at.desc()).all()
    total_invited = len(my_referrals)
    total_earned = sum(r.referrer_coins for r in my_referrals)
    return render_template(
        "referral.html",
        ref_code=code,
        ref_link=ref_link,
        share_message=share_message,
        ref_cfg=cfg,
        my_referrals=my_referrals,
        total_invited=total_invited,
        total_earned=total_earned,
    )


@app.route("/admin/referrals")
@admin_required()
def admin_referrals_page():
    cfg = _get_referral_settings()
    records = ReferralRecord.query.order_by(ReferralRecord.created_at.desc()).limit(200).all()
    total_refs = ReferralRecord.query.count()
    total_coins_paid = db.session.query(
        db.func.coalesce(db.func.sum(ReferralRecord.referrer_coins + ReferralRecord.referred_coins), 0)
    ).scalar() or 0
    return render_template(
        "admin/referrals.html",
        admin_page="referrals",
        ref_cfg=cfg,
        records=records,
        total_refs=total_refs,
        total_coins_paid=int(total_coins_paid),
    )


@app.route("/api/admin/referrals/save", methods=["POST"])
@admin_required()
def api_admin_referrals_save():
    d = request.get_json(silent=True) or request.form or {}
    enabled = "1" if str(d.get("referral_enabled", "1")).strip().lower() in {"1", "true", "on", "yes"} else "0"
    try:
        ref_coins = max(0, int(d.get("referral_referrer_coins", 20)))
    except Exception:
        ref_coins = 20
    try:
        new_coins = max(0, int(d.get("referral_new_user_coins", 20)))
    except Exception:
        new_coins = 20
    base_url = (d.get("referral_base_url") or "").strip().rstrip("/")
    share_text = (d.get("referral_share_text") or "").strip()[:500]
    title = (d.get("referral_title") or "Refer & Earn Coins").strip()[:120]
    subtitle = (d.get("referral_subtitle") or "").strip()[:240]

    try:
        max_uses = max(0, int(d.get("referral_max_uses_per_user", 0)))
    except Exception:
        max_uses = 0
    updates = {
        "referral_enabled": enabled,
        "referral_referrer_coins": str(ref_coins),
        "referral_new_user_coins": str(new_coins),
        "referral_max_uses_per_user": str(max_uses),
        "referral_base_url": base_url,
        "referral_share_text": share_text,
        "referral_title": title,
        "referral_subtitle": subtitle,
    }
    for k, v in updates.items():
        row = PlatformSetting.query.filter_by(key=k).first()
        if row:
            row.value = v
        else:
            db.session.add(PlatformSetting(key=k, value=v))
    db.session.commit()
    return jsonify({"ok": True, "message": "Referral settings saved successfully!"})



@app.route("/api/admin/tournament/<int:tid>/players", methods=["GET"])
@admin_required()
def api_admin_tournament_players(tid):
    t = db.session.get(Tournament, tid)
    if not t:
        return jsonify({"ok": False, "error": "Tournament not found."}), 404
    parts = TournamentParticipant.query.filter_by(tournament_id=tid).order_by(TournamentParticipant.id.asc()).all()
    items = []
    for p in parts:
        u = p.user
        items.append({
            "id": p.id,
            "user_id": p.user_id,
            "account_code": (u.account_code if u else "") or str(p.user_id),
            "full_name": (u.full_name if u else "") or "",
            "game_uid": p.game_uid or (u.game_uid if u else ""),
            "game_name": p.game_name or (u.game_name if u else ""),
            "entry_paid": p.entry_paid or 0,
        })
    return jsonify({"ok": True, "players": items, "joined_count": len(items), "total_slots": t.total_slots})


@app.route("/api/admin/tournament/<int:tid>/players/bulk-add", methods=["POST"])
@admin_required()
def api_admin_tournament_players_bulk_add(tid):
    t = db.session.get(Tournament, tid)
    if not t:
        return jsonify({"ok": False, "error": "Tournament not found."}), 404
    d = request.get_json(silent=True) or {}
    rows = d.get("players") or []
    added, updated, errors = 0, 0, []
    for idx, r in enumerate(rows, 1):
        acc = str(r.get("account_id") or "").strip()
        uid = str(r.get("game_uid") or "").strip()[:40]
        name = str(r.get("game_name") or "").strip()[:80]
        if not (acc or uid or name):
            continue
        if uid and not uid.isdigit():
            errors.append(f"Row {idx}: Game UID must be numbers only.")
            continue
        u = None
        if acc:
            u = User.query.filter_by(account_code=acc).first()
            if not u and acc.isdigit():
                u = db.session.get(User, int(acc))
        if not u and uid:
            u = User.query.filter_by(game_uid=uid).first()
        if not u:
            errors.append(f"Row {idx}: Account ID/UID not found.")
            continue
        final_uid = uid or (u.game_uid or "")
        final_name = name or (u.game_name or u.full_name or "Player")
        ep = TournamentParticipant.query.filter_by(tournament_id=t.id, user_id=u.id).first()
        if ep:
            ep.game_uid = final_uid or ep.game_uid
            ep.game_name = final_name or ep.game_name
            updated += 1
        else:
            if (t.joined_count or 0) >= (t.total_slots or 0):
                errors.append(f"Row {idx}: Slots full ({t.joined_count}/{t.total_slots}).")
                break
            db.session.add(TournamentParticipant(
                tournament_id=t.id, user_id=u.id,
                game_uid=final_uid, game_name=final_name,
                entry_paid=0, status="joined",
            ))
            t.joined_count = int(t.joined_count or 0) + 1
            added += 1
    db.session.commit()
    msg = f"Added {added}, updated {updated}."
    if errors:
        msg += " " + " | ".join(errors[:2])
    return jsonify({"ok": True, "added": added, "updated": updated, "errors": errors, "message": msg})


@app.route("/api/admin/tournament/player/update", methods=["POST"])
@admin_required()
def api_admin_tournament_player_update():
    d = request.get_json(silent=True) or {}
    pid = _safe_int(d.get("id"), 0)
    ep = db.session.get(TournamentParticipant, pid) if pid else None
    if not ep:
        return jsonify({"ok": False, "error": "Player entry not found."}), 404
    uid = (d.get("game_uid") or "").strip()[:40]
    name = (d.get("game_name") or "").strip()[:80]
    if uid and not uid.isdigit():
        return jsonify({"ok": False, "error": "Game UID must be numbers only."}), 400
    if uid:
        ep.game_uid = uid
    if name:
        ep.game_name = name
    db.session.commit()
    return jsonify({"ok": True, "message": "Player updated!"})


@app.route("/api/admin/tournament/player/delete", methods=["POST"])
@admin_required()
def api_admin_tournament_player_delete():
    d = request.get_json(silent=True) or {}
    pid = _safe_int(d.get("id"), 0)
    ep = db.session.get(TournamentParticipant, pid) if pid else None
    if not ep:
        return jsonify({"ok": False, "error": "Player entry not found."}), 404
    t = db.session.get(Tournament, ep.tournament_id)
    db.session.delete(ep)
    if t and (t.joined_count or 0) > 0:
        t.joined_count = int(t.joined_count) - 1
    db.session.commit()
    return jsonify({"ok": True, "message": "Player removed from tournament!"})



@app.route("/api/push/register", methods=["POST"])
@rate_limit(20, 60)
def api_push_register():
    d = request.get_json(silent=True) or {}
    tok = (d.get("token") or "").strip()[:512]
    if not tok:
        return jsonify({"ok": False, "error": "Token required."}), 400
    db_path = Path(app.instance_path) / "tournament.db"
    con = sqlite3.connect(str(db_path))
    con.execute("CREATE TABLE IF NOT EXISTS push_tokens (id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT UNIQUE, updated_at TEXT)")
    con.execute("INSERT OR REPLACE INTO push_tokens (token, updated_at) VALUES (?, ?)", (tok, datetime.utcnow().isoformat()))
    con.commit()
    con.close()
    return jsonify({"ok": True})



# === ZX_NOTIF_SW_ROUTES ===
@app.route("/firebase-messaging-sw.js")
def _zx_fcm_sw():
    return app.send_static_file("firebase-messaging-sw.js")

@app.route("/sw.js")
def _zx_app_sw():
    return app.send_static_file("sw.js")

@app.route("/manifest.json")
def _zx_manifest():
    return app.send_static_file("manifest.json")



def _lookup_google_email(id_token, uid):
    """Ask Firebase Auth for the Google email of an already verified ID token."""
    import urllib.request
    api_key = os.environ.get("FIREBASE_WEB_API_KEY", "AIzaSyDtvlCEf6sx_86h_u22DQc5DEEdhO41XRE")
    req = urllib.request.Request(
        "https://identitytoolkit.googleapis.com/v1/accounts:lookup?key=" + api_key,
        data=json.dumps({"idToken": id_token}).encode(),
        headers={"Content-Type": "application/json", "Referer": request.host_url},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            user = json.load(resp)["users"][0]
        if user.get("localId") != uid:
            return ""
        emails = [user.get("email")] + [p.get("email") for p in user.get("providerUserInfo", [])
                                        if p.get("providerId") == "google.com"]
        return next((e for e in emails if e), "").strip().lower()
    except Exception as exc:
        app.logger.warning("Firebase account lookup failed: %s", exc)
        return ""


@app.route("/api/firebase/session", methods=["POST"])
@rate_limit(20, 60)
def api_firebase_session():
    d = request.get_json(silent=True) or {}
    id_token = (d.get("id_token") or "").strip()
    if not id_token:
        return jsonify({"ok": False, "error": "Missing Firebase ID token."}), 400
    try:
        from fcm_helper import get_auth_app
        from firebase_admin import auth as fb_auth
        fb_app, has_key = get_auth_app()
        decoded = fb_auth.verify_id_token(id_token, app=fb_app, check_revoked=has_key)
    except Exception as exc:
        app.logger.warning("Firebase token verify failed: %s", exc)
        return jsonify({"ok": False, "error": "Invalid or expired Firebase token."}), 401

    uid = decoded.get("uid")
    identities = (decoded.get("firebase") or {}).get("identities") or {}
    email = (decoded.get("email") or next(iter(identities.get("email") or []), "")).strip().lower()
    email_verified = bool(decoded.get("email_verified", False))
    provider = ((decoded.get("firebase") or {}).get("sign_in_provider") or "google.com")
    if not email and has_key:
        try:
            record = fb_auth.get_user(uid, app=fb_app)
            emails = [record.email] + [p.email for p in record.provider_data if p.provider_id == "google.com"]
            email = next((e for e in emails if e), "").strip().lower()
        except Exception as exc:
            app.logger.warning("Firebase user lookup failed: %s", exc)
    if not email:
        email = _lookup_google_email(id_token, uid)
    if not email:
        app.logger.warning("No email for Firebase login: provider=%s has_key=%s claims=%s", provider, has_key, sorted(decoded))
        return jsonify({"ok": False, "error": "Google account email is required. (v3)"}), 400

    user = User.query.filter_by(firebase_uid=uid).first()
    if not user:
        existing = User.query.filter(func.lower(User.email) == email).first()
        if existing:
            if not email_verified:
                return jsonify({"ok": False, "error": "Verify your email before linking accounts."}), 409
            user = existing
            user.firebase_uid = uid
            user.auth_provider = provider
            user.email_verified = True
            user.firebase_linked_at = datetime.utcnow()
        else:
            profile = d.get("profile") or {}
            full_name = (profile.get("full_name") or decoded.get("name") or email.split("@")[0])[:100]
            game_name = (profile.get("game_name") or full_name)[:80]
            game_uid = "".join(c for c in str(profile.get("game_uid") or "") if c.isdigit())[:40]
            mobile_number = (profile.get("mobile_number") or "")[:20]
            user = User(
                account_code=_generate_account_code(),
                referral_code=_generate_referral_code(),
                full_name=full_name,
                email=email,
                phone=mobile_number,
                password_hash=generate_password_hash(secrets.token_urlsafe(24)),
                game_name=game_name,
                game_uid=game_uid,
                mobile_number=mobile_number,
                firebase_uid=uid,
                auth_provider=provider,
                email_verified=email_verified,
                firebase_linked_at=datetime.utcnow(),
            )
            db.session.add(user)
            db.session.flush()
            db.session.add(Wallet(user_id=user.id, balance=0))
    else:
        user.email_verified = email_verified or user.email_verified
        user.auth_provider = provider

    if not user.is_active_user:
        return jsonify({"ok": False, "error": "Your account is suspended. Contact support."}), 403

    db.session.commit()
    login_user(user, remember=bool(d.get("remember", True)))
    session["zx_welcome_popup"] = True
    red = _safe_next_url(d.get("next"), "/dashboard")
    return jsonify({"ok": True, "message": "Signed in with Google!", "redirect": red})

if __name__ == "__main__":
    app.run(host=Config.HOST, port=Config.PORT, debug=Config.DEBUG)


import os
from flask import url_for

@app.context_processor
def inject_branding():
    fallback = url_for('static', filename='images/logo.svg') + '?v=20261230'
    logo_file = None
    try:
        conn = get_db_connection()
        row = conn.execute(
            "SELECT value FROM settings WHERE key = 'logo_file'"
        ).fetchone()
        conn.close()
        if row and row['value']:
            logo_file = row['value']
    except Exception:
        logo_file = None

    if logo_file:
        full_path = os.path.join(app.static_folder, 'uploads', 'branding', logo_file)
        if os.path.isfile(full_path):
            mtime = int(os.path.getmtime(full_path))
            logo_url = url_for('static', filename=f'uploads/branding/{logo_file}') + f'?v={mtime}'
            return {'navbar_logo': logo_url}

    return {'navbar_logo': fallback}
