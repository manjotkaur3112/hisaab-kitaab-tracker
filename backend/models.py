from datetime import date, datetime
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(15), unique=True, nullable=False)   # 10-digit login id
    password_hash = db.Column(db.String(255), nullable=False)
    village = db.Column(db.String(120), default="")
    lang = db.Column(db.String(5), default="pa")
    sms_enabled = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # shared account: members point to the owner whose data they use
    owner_id = db.Column(db.Integer, nullable=True, index=True)
    invite_code = db.Column(db.String(12), nullable=True, index=True)
    weekly_sms = db.Column(db.Boolean, default=False)
    weekly_wa = db.Column(db.Boolean, default=False)
    last_weekly = db.Column(db.Date, nullable=True)
    reset_requested_at = db.Column(db.DateTime, nullable=True)


class Worker(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(15), default="")
    village = db.Column(db.String(120), default="")
    entries = db.relationship("Entry", backref="worker", cascade="all, delete-orphan",
                              order_by="Entry.date")
    payments = db.relationship("Payment", backref="worker", cascade="all, delete-orphan",
                               order_by="Payment.date")

    settlements = db.relationship("Settlement", backref="worker", cascade="all, delete-orphan",
                                  order_by="Settlement.id.desc()")

    @property
    def open_entries(self):
        return [e for e in self.entries if e.settlement_id is None]

    @property
    def open_payments(self):
        return [p for p in self.payments if p.settlement_id is None]

    @property
    def quantity(self):
        return sum(e.quantity for e in self.open_entries)

    @property
    def earned(self):
        return sum(e.total for e in self.open_entries)

    @property
    def paid(self):
        return sum(p.amount for p in self.open_payments)

    @property
    def cash_paid(self):
        return sum(p.amount for p in self.open_payments if p.kind == "cash")

    @property
    def goods_paid(self):
        return sum(p.amount for p in self.open_payments if p.kind == "goods")

    @property
    def balance(self):
        """Positive = farmer still has to pay worker. Negative = worker took extra."""
        return self.earned - self.paid


class Crop(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    key = db.Column(db.String(30), default="")          # built-in crop key (translated name)
    name = db.Column(db.String(80), nullable=False)
    unit = db.Column(db.String(30), nullable=False, default="kg")
    default_rate = db.Column(db.Float, nullable=False, default=0)


class Entry(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("worker.id"), nullable=False)
    crop_id = db.Column(db.Integer, db.ForeignKey("crop.id"), nullable=True)
    date = db.Column(db.Date, default=date.today, nullable=False)
    quantity = db.Column(db.Float, nullable=False, default=0)
    rate = db.Column(db.Float, nullable=False, default=0)
    note = db.Column(db.String(200), default="")
    settlement_id = db.Column(db.Integer, nullable=True, index=True)
    client_id = db.Column(db.String(40), nullable=True, index=True)   # offline-sync de-duplication
    crop = db.relationship("Crop")

    @property
    def total(self):
        return round(self.quantity * self.rate, 2)


class Payment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("worker.id"), nullable=False)
    date = db.Column(db.Date, default=date.today, nullable=False)
    amount = db.Column(db.Float, nullable=False, default=0)
    kind = db.Column(db.String(10), nullable=False, default="cash")  # cash | goods
    shop = db.Column(db.String(120), default="")
    item = db.Column(db.String(200), default="")
    note = db.Column(db.String(200), default="")
    settlement_id = db.Column(db.Integer, nullable=True, index=True)
    client_id = db.Column(db.String(40), nullable=True, index=True)


class Settlement(db.Model):
    """A closed account: everything up to this date was settled and the balance reset to zero."""
    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("worker.id"), nullable=False, index=True)
    date = db.Column(db.Date, default=date.today, nullable=False)
    quantity = db.Column(db.Float, default=0)
    earned = db.Column(db.Float, default=0)
    paid_before = db.Column(db.Float, default=0)       # already given before the final payment
    final_payment = db.Column(db.Float, default=0)     # paid now to clear the account
    written_off = db.Column(db.Float, default=0)       # worker had taken more than earned


class SmsLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    worker_name = db.Column(db.String(120), default="")
    phone = db.Column(db.String(20), default="")
    body = db.Column(db.Text, default="")
    channel = db.Column(db.String(10), default="sms")   # sms | whatsapp
    status = db.Column(db.String(10), default="demo")   # sent | failed | demo
    detail = db.Column(db.String(200), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)



class AIExecution(db.Model):
    """Audit trail for AI gateway calls; never stores API keys or full private prompts."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, nullable=True, index=True)
    provider = db.Column(db.String(40), nullable=False)
    model = db.Column(db.String(100), nullable=False)
    task = db.Column(db.String(40), default="general")
    status = db.Column(db.String(20), nullable=False)
    latency_ms = db.Column(db.Integer, default=0)
    input_chars = db.Column(db.Integer, default=0)
    output_chars = db.Column(db.Integer, default=0)
    input_tokens_est = db.Column(db.Integer, default=0)
    output_tokens_est = db.Column(db.Integer, default=0)
    estimated_cost_usd = db.Column(db.Float, default=0)
    error = db.Column(db.String(500), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class AIProviderSettings(db.Model):
    """Per-account AI routing preferences; provider credentials remain in the environment."""
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    mode = db.Column(db.String(20), nullable=False, default="auto")
    preferred_provider = db.Column(db.String(20), nullable=False, default="gemini")
    enabled_providers = db.Column(db.Text, nullable=False,
                                  default='["gemini","groq","openrouter"]')
    fallback_order = db.Column(db.Text, nullable=False,
                               default='["gemini","groq","openrouter"]')
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AIProviderHealth(db.Model):
    """Verified provider checks and request outcomes, with no credential storage."""
    provider = db.Column(db.String(20), primary_key=True)
    status = db.Column(db.String(20), nullable=False, default="untested")
    last_checked_at = db.Column(db.DateTime, nullable=True)
    last_success_at = db.Column(db.DateTime, nullable=True)
    last_latency_ms = db.Column(db.Integer, nullable=True)
    last_model = db.Column(db.String(100), nullable=False, default="")
    configured_model = db.Column(db.String(100), nullable=False, default="")
    last_error = db.Column(db.String(500), nullable=False, default="")
