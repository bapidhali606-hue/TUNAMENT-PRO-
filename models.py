from datetime import datetime, timedelta
from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash

db = SQLAlchemy()


class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    account_code = db.Column(db.String(16), unique=True, index=True)
    full_name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    phone = db.Column(db.String(30), default="")
    password_hash = db.Column(db.String(255), nullable=False)
    game_name = db.Column(db.String(80), nullable=False, default="")
    game_uid = db.Column(db.String(40), nullable=False, default="", index=True)
    mobile_number = db.Column(db.String(20), nullable=False, default="")
    avatar = db.Column(db.String(255), default="/static/images/default-avatar.svg")
    is_active_user = db.Column(db.Boolean, default=True, nullable=False)
    firebase_uid = db.Column(db.String(128), unique=True, index=True, nullable=True)
    auth_provider = db.Column(db.String(32), default="local", nullable=False)
    email_verified = db.Column(db.Boolean, default=False, nullable=False)
    firebase_linked_at = db.Column(db.DateTime, nullable=True)
    reset_token = db.Column(db.String(100), nullable=True)
    last_checkin_date = db.Column(db.String(20), nullable=True)
    referral_code = db.Column(db.String(24), unique=True, index=True, nullable=True)
    referred_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    wallet = db.relationship("Wallet", backref="user", uselist=False, cascade="all, delete-orphan")
    participations = db.relationship("TournamentParticipant", backref="user", lazy="dynamic", cascade="all, delete-orphan")
    results = db.relationship("MatchResult", backref="user", lazy="dynamic", cascade="all, delete-orphan")

    @property
    def is_active(self):
        return self.is_active_user

    def get_id(self):
        return f"user:{self.id}"


class Admin(db.Model):
    __tablename__ = "admins"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, default="ZX OM FF Admin")
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(30), nullable=False, default="superadmin")
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Tournament(db.Model):
    __tablename__ = "tournaments"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(140), nullable=False)
    game = db.Column(db.String(40), nullable=False, default="Free Fire", index=True)
    mode = db.Column(db.String(30), nullable=False, default="Solo")
    map_name = db.Column(db.String(60), nullable=False, default="Bermuda")
    banner_url = db.Column(db.String(300), default="")
    start_datetime = db.Column(db.String(40), nullable=False)
    prize_pool = db.Column(db.Integer, nullable=False, default=500)
    entry_fee = db.Column(db.Integer, nullable=False, default=10)
    per_kill_reward = db.Column(db.Integer, nullable=False, default=5)
    total_slots = db.Column(db.Integer, nullable=False, default=48)
    joined_count = db.Column(db.Integer, nullable=False, default=0)
    room_id = db.Column(db.String(60), default="")
    room_password = db.Column(db.String(60), default="")
    room_version = db.Column(db.Integer, nullable=False, default=0)
    rules = db.Column(db.Text, default="No hacks, no teaming, no emulators. Take a result screenshot to claim your prize.")
    status = db.Column(db.String(30), nullable=False, default="Active", index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    participants = db.relationship("TournamentParticipant", backref="tournament", lazy="dynamic", cascade="all, delete-orphan")
    results = db.relationship("MatchResult", backref="tournament", lazy="dynamic", cascade="all, delete-orphan")


class TournamentParticipant(db.Model):
    __tablename__ = "tournament_participants"
    id = db.Column(db.Integer, primary_key=True)
    tournament_id = db.Column(db.Integer, db.ForeignKey("tournaments.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    game_uid = db.Column(db.String(40), nullable=False, default="")
    game_name = db.Column(db.String(80), nullable=False, default="")
    entry_paid = db.Column(db.Integer, nullable=False, default=0)
    status = db.Column(db.String(20), nullable=False, default="joined")
    joined_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint("tournament_id", "user_id", name="uq_tournament_user"),)


class MatchResult(db.Model):
    __tablename__ = "match_results"
    id = db.Column(db.Integer, primary_key=True)
    tournament_id = db.Column(db.Integer, db.ForeignKey("tournaments.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    rank_pos = db.Column(db.Integer, nullable=False, default=1)
    kills = db.Column(db.Integer, nullable=False, default=0)
    points = db.Column(db.Integer, nullable=False, default=0)
    reward_amount = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint("tournament_id", "user_id", name="uq_result_tour_user"),)


class PrizeClaim(db.Model):
    __tablename__ = "prize_claims"
    id = db.Column(db.Integer, primary_key=True)
    tournament_id = db.Column(db.Integer, db.ForeignKey("tournaments.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    game_uid = db.Column(db.String(40), nullable=False, default="")
    game_name = db.Column(db.String(80), nullable=False, default="")
    rank_pos = db.Column(db.Integer, nullable=False, default=1)
    kills = db.Column(db.Integer, nullable=False, default=0)
    suggested_amount = db.Column(db.Integer, nullable=False, default=0)
    approved_amount = db.Column(db.Integer, nullable=False, default=0)
    upi_id = db.Column(db.String(100), default="")
    note = db.Column(db.String(255), default="")
    screenshot_filename = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    admin_note = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint("tournament_id", "user_id", name="uq_prize_claim_tour_user"),)
    tournament = db.relationship("Tournament", backref=db.backref("prize_claims", lazy="dynamic", cascade="all, delete-orphan"))
    user = db.relationship("User", backref=db.backref("prize_claims", lazy="dynamic", cascade="all, delete-orphan"))


class Wallet(db.Model):
    __tablename__ = "wallets"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    balance = db.Column(db.Float, nullable=False, default=0)
    coins = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (db.CheckConstraint("balance >= 0", name="ck_balance_non_negative"),)


class WalletTransaction(db.Model):
    __tablename__ = "wallet_transactions"
    id = db.Column(db.Integer, primary_key=True)
    ref_id = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    tx_type = db.Column(db.String(40), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    balance_after = db.Column(db.Float, nullable=False)
    description = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship("User", backref=db.backref("transactions", lazy="dynamic"))


class PaymentOrder(db.Model):
    __tablename__ = "payment_orders"
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    gateway = db.Column(db.String(32), nullable=False, default="famgateway")
    amount = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(30), nullable=False, default="pending", index=True)
    gateway_txn_id = db.Column(db.String(120), default="")
    payment_url = db.Column(db.Text, default="")
    raw_request = db.Column(db.Text, default="{}")
    raw_response = db.Column(db.Text, default="{}")
    callback_payload = db.Column(db.Text, default="{}")
    credited = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (db.CheckConstraint("amount > 0", name="ck_payment_amount_positive"),)
    user = db.relationship("User", backref=db.backref("payment_orders", lazy="dynamic"))


class DepositRequest(db.Model):
    __tablename__ = "deposit_requests"
    id = db.Column(db.Integer, primary_key=True)
    ref_id = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Integer, nullable=False)
    utr_number = db.Column(db.String(80), unique=True, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship("User", backref=db.backref("deposits", lazy="dynamic"))


class Reward(db.Model):
    __tablename__ = "rewards"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    reward_type = db.Column(db.String(30), nullable=False, default="daily")
    amount = db.Column(db.Integer, nullable=False, default=5)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class RewardClaim(db.Model):
    __tablename__ = "reward_claims"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    reward_id = db.Column(db.Integer, db.ForeignKey("rewards.id", ondelete="SET NULL"), nullable=True)
    claim_key = db.Column(db.String(120), unique=True, nullable=False)
    amount = db.Column(db.Integer, nullable=False, default=0)
    status = db.Column(db.String(20), nullable=False, default="approved")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship("User", backref=db.backref("reward_claims", lazy="dynamic"))


class Task(db.Model):
    __tablename__ = "tasks"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(140), nullable=False)
    description = db.Column(db.String(255), default="")
    action_url = db.Column(db.String(255), default="")
    reward_amount = db.Column(db.Integer, nullable=False, default=5)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class SupportTicket(db.Model):
    __tablename__ = "support_tickets"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    subject = db.Column(db.String(160), nullable=False)
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="open")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship("User", backref=db.backref("tickets", lazy="dynamic"))
    replies = db.relationship(
        "SupportReply",
        backref="ticket",
        lazy="select",
        order_by="SupportReply.created_at.asc()",
        cascade="all, delete-orphan",
    )


class SupportReply(db.Model):
    __tablename__ = "support_replies"
    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey("support_tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    sender_role = db.Column(db.String(20), nullable=False, default="admin")
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Notification(db.Model):
    __tablename__ = "notifications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    title = db.Column(db.String(140), nullable=False)
    message = db.Column(db.Text, nullable=False)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class PlatformSetting(db.Model):
    __tablename__ = "platform_settings"
    key = db.Column(db.String(80), primary_key=True)
    value = db.Column(db.Text, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AuditLog(db.Model):
    __tablename__ = "audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    admin_id = db.Column(db.Integer, db.ForeignKey("admins.id", ondelete="SET NULL"), nullable=True)
    action = db.Column(db.String(80), nullable=False)
    details = db.Column(db.Text, default="")
    ip_address = db.Column(db.String(64), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class UpdateButton(db.Model):
    __tablename__ = "update_buttons"
    id = db.Column(db.Integer, primary_key=True)
    label = db.Column(db.String(60), nullable=False)
    url = db.Column(db.String(255), nullable=False)
    style = db.Column(db.String(20), nullable=False, default="primary")
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


def seed_initial_data(app_config):
    defaults = {
        "platform_name": "ZX OM FF",
        "platform_tagline": "ESPORTS TOURNAMENT PLATFORM",
        "logo_url": "/static/images/logo.svg",
        "whatsapp_url": "https://wa.me/19289142507",
        "telegram_url": "https://t.me/Zx_OM_FF_07",
        "support_email": "support@zxomff.com",
        "maintenance_mode": "0",
        "daily_checkin_pts": "25",
        "welcome_pts": "50",
        "famgateway_url": str(app_config.get("FAMGATEWAY_URL", "")),
        "famgateway_key": "",
        "update_enabled": "0",
        "update_version": "1.0",
        "update_title": "Update Available",
        "update_message": "A new update for ZX OM FF is available. Join our Telegram Channel or WhatsApp to get the latest version.",
        "update_primary_url": "",
        "update_force": "0",
        "update_revision": "1",
    }
    for k, v in defaults.items():
        if not db.session.get(PlatformSetting, k):
            db.session.add(PlatformSetting(key=k, value=v))

    # Never provision an administrator with a hard-coded/default password.
    # A new installation must explicitly provide both values in its private .env.
    admin_email = (app_config.get("DEFAULT_ADMIN_EMAIL") or "").strip().lower()
    admin_password = app_config.get("DEFAULT_ADMIN_PASSWORD") or ""
    if Admin.query.count() == 0 and admin_email and len(admin_password) >= 12:
        db.session.add(Admin(
            name="ZX OM FF Admin",
            email=admin_email,
            password_hash=generate_password_hash(admin_password),
            role="superadmin",
        ))

    if Tournament.query.count() == 0:
        now = datetime.now()
        samples = [
            ("ZX OM FF ₹10 Solo Rush", "Free Fire", "Solo", "Bermuda", 1, 350, 10, 5, 48, "Active"),
            ("ZX OM FF ₹20 Duo Clash", "Free Fire", "Duo", "Purgatory", 2, 700, 20, 8, 48, "Active"),
            ("ZX OM FF ₹30 Squad Pro", "Free Fire", "Squad", "Kalahari", 3, 1200, 30, 10, 48, "Active"),
            ("ZX OM FF ₹15 CODM Solo", "Call of Duty", "Solo", "Isolated", 2, 500, 15, 6, 50, "Active"),
        ]
        for title, game, mode, mp, days, pool, fee, per_kill, slots, status in samples:
            dt = (now + timedelta(days=days)).strftime("%Y-%m-%d 20:00")
            db.session.add(Tournament(
                title=title, game=game, mode=mode, map_name=mp,
                start_datetime=dt, prize_pool=pool, entry_fee=fee,
                per_kill_reward=per_kill, total_slots=slots, status=status,
            ))

    if Task.query.count() == 0:
        db.session.add_all([
            Task(
                title="Join ZX OM FF WhatsApp Community",
                description="Tap Claim to open WhatsApp and earn ₹2 bonus.",
                action_url="https://wa.me/19289142507",
                reward_amount=2,
            ),
            Task(
                title="Join ZX OM FF Telegram Channel",
                description="Tap Claim to open @Zx_OM_FF_07 and earn ₹3 bonus.",
                action_url="https://t.me/Zx_OM_FF_07",
                reward_amount=3,
            ),
        ])

    if UpdateButton.query.count() == 0:
        db.session.add_all([
            UpdateButton(
                label="Telegram Channel",
                url="https://t.me/Zx_OM_FF_07",
                style="primary",
                sort_order=1,
                is_active=True,
            ),
            UpdateButton(
                label="WhatsApp",
                url="https://wa.me/19289142507",
                style="success",
                sort_order=2,
                is_active=True,
            ),
        ])

    if Reward.query.count() == 0:
        db.session.add_all([
            Reward(title="Starter Cyber Drop", reward_type="offer", amount=50, is_active=True),
            Reward(title="Arena Warmup Bonus", reward_type="offer", amount=30, is_active=True),
            Reward(title="Community Squad Pack", reward_type="offer", amount=20, is_active=True),
        ])
    db.session.commit()

class LeaderboardEntry(db.Model):
    __tablename__ = "leaderboard_entries"
    id = db.Column(db.Integer, primary_key=True)
    player_name = db.Column(db.String(120), nullable=False)
    game_uid = db.Column(db.String(60), default="")
    matches_played = db.Column(db.Integer, default=0)
    wins = db.Column(db.Integer, default=0)
    kills = db.Column(db.Integer, default=0)
    prize_won = db.Column(db.Float, default=0.0)


class ReferralRecord(db.Model):
    __tablename__ = "referral_records"
    id = db.Column(db.Integer, primary_key=True)
    referrer_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    referred_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    referral_code = db.Column(db.String(24), nullable=False, index=True)
    referrer_coins = db.Column(db.Integer, nullable=False, default=20)
    referred_coins = db.Column(db.Integer, nullable=False, default=20)
    status = db.Column(db.String(20), nullable=False, default="rewarded")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    referrer = db.relationship("User", foreign_keys=[referrer_id], backref=db.backref("referrals_made", lazy="dynamic"))
    referred = db.relationship("User", foreign_keys=[referred_id], backref=db.backref("referral_received", uselist=False))
