import csv
import io
import json
import os
import secrets
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse

from flask import (Flask, Response, abort, flash, g, has_request_context, redirect,
                   render_template, request, send_from_directory, session, url_for)
from itsdangerous import URLSafeTimedSerializer
from sqlalchemy import inspect, text
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))
except ImportError:
    pass

from . import ai, chat_service, scan_service, sms_service, voice_service
from .models import (AIExecution, AIProviderHealth, AIProviderSettings, Crop, Entry,
                     Payment, Settlement, SmsLog, User, Worker, db)
from .translations import CROPS, CROP_BY_KEY, LANGS, tr

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTANCE_DIR = os.path.join(PROJECT_DIR, "instance")
STATIC_DIR = os.path.join(PROJECT_DIR, "frontend", "static")
TEMPLATE_DIR = os.path.join(PROJECT_DIR, "frontend", "templates")
UPLOAD_DIR = os.path.join(STATIC_DIR, "uploads")
ALLOWED = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
AUDIO_ALLOWED = {".webm", ".m4a", ".mp4", ".ogg", ".wav"}
IST = timezone(timedelta(hours=5, minutes=30))
os.makedirs(INSTANCE_DIR, exist_ok=True)
os.makedirs(UPLOAD_DIR, exist_ok=True)


def get_secret_key():
    """SECRET_KEY from .env, otherwise a random key created once and kept in instance/."""
    key = os.environ.get("SECRET_KEY")
    if key and key != "change-this-to-any-random-text":
        return key
    path = os.path.join(INSTANCE_DIR, "secret.key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    return open(path).read().strip()


app = Flask(__name__, template_folder=TEMPLATE_DIR, static_folder=STATIC_DIR)
database_url = os.environ.get("DATABASE_URL", "").strip()
if database_url.startswith("postgres://"):
    database_url = "postgresql+psycopg://" + database_url[len("postgres://"):]
elif database_url.startswith("postgresql://"):
    database_url = "postgresql+psycopg://" + database_url[len("postgresql://"):]
app.config.update(
    SECRET_KEY=get_secret_key(),
    SQLALCHEMY_DATABASE_URI=database_url or ("sqlite:///" + os.path.join(INSTANCE_DIR, "hisaab.db")),
    SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True} if database_url else {},
    MAX_CONTENT_LENGTH=12 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0").lower() in ("1", "true", "yes"),
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)
db.init_app(app)

PUBLIC = {"login", "register", "forgot", "reset_password", "set_lang", "static",
          "service_worker", "manifest"}


# ---------- helpers ----------
def lang():
    code = session.get("lang", "pa")
    return code if code in LANGS else "pa"


def T(key, lc=None):
    return tr(lc or (lang() if has_request_context() else "pa"), key)


def t(key):
    return T(key)


def num(value, default=0.0):
    try:
        return float(str(value).replace(",", "").replace("₹", "").strip())
    except (TypeError, ValueError):
        return default


def to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def pdate(value):
    try:
        return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return date.today()


def money(v):
    v = v or 0
    return f"₹{v:,.0f}" if abs(v - round(v)) < 0.005 else f"₹{v:,.2f}"


def qty(v):
    return f"{v:,.0f}" if abs(v - round(v)) < 0.005 else f"{v:,.2f}"


def crop_name(crop, lc=None):
    if not crop:
        return ""
    builtin = CROP_BY_KEY.get(crop.key)
    return builtin["names"].get(lc or lang(), crop.name) if builtin else crop.name


def clean_phone(raw):
    return sms_service.normalize_phone(raw)


def safe_next(target):
    return target if target and target.startswith("/") and not target.startswith("//") else url_for("index")


def csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def valid_csrf_token():
    provided = request.form.get("_csrf_token") or request.headers.get("X-CSRF-Token")
    expected = session.get("_csrf_token", "")
    return bool(provided and expected and secrets.compare_digest(provided, expected))


def new_code():
    while True:
        code = secrets.token_hex(3).upper()
        if not User.query.filter_by(invite_code=code).first():
            return code


@app.context_processor
def inject():
    return dict(t=t, LANGS=LANGS, current_lang=lang(), lang_dir=LANGS[lang()][3],
                speech_code=LANGS[lang()][1], money=money, qty=qty, crop_name=crop_name,
                csrf_token=csrf_token)


@app.before_request
def load_user():
    g.user = db.session.get(User, session["uid"]) if "uid" in session else None
    g.owner = (db.session.get(User, g.user.owner_id) or g.user) if g.user and g.user.owner_id else g.user
    if request.endpoint and request.endpoint not in PUBLIC and not g.user:
        if request.path.startswith("/api/"):
            return {"error": "login required"}, 401
        return redirect(url_for("login", next=request.path))


def my_worker(wid):
    w = db.session.get(Worker, wid)
    if not w or w.user_id != g.owner.id:
        abort(404)
    return w


def my_crop(cid):
    c = db.session.get(Crop, to_int(cid))
    return c if c and c.user_id == g.owner.id else None


def my_workers():
    return Worker.query.filter_by(user_id=g.owner.id).order_by(Worker.name).all()


def my_crops():
    return Crop.query.filter_by(user_id=g.owner.id).order_by(Crop.name).all()


def seed_crops(user):
    for c in CROPS:
        db.session.add(Crop(user_id=user.id, key=c["key"], name=c["names"]["en"],
                            unit=c["unit"], default_rate=c["rate"]))


def find_or_create_worker(name):
    name = (name or "").strip()
    if not name:
        return None
    w = Worker.query.filter(Worker.user_id == g.owner.id,
                            db.func.lower(Worker.name) == name.lower()).first()
    if not w:
        w = Worker(user_id=g.owner.id, name=name, phone="")
        db.session.add(w)
        db.session.flush()
    return w


def scan_worker_selection(choice, new_name):
    if choice == "new":
        name = (new_name or "").strip()
        if not name:
            abort(400, description="Enter a name for the new person.")
        return find_or_create_worker(name)
    if not choice:
        return None
    if not str(choice).isdigit():
        abort(400, description="Choose an existing person or add a new person.")
    return my_worker(int(choice))


def normalize(data, crop):
    """Clean AI output so the review form always gets proper numbers/dates."""
    has_ledger_rows = (
        any(num(row.get("quantity")) > 0 for row in data["entries"])
        or any(num(row.get("amount")) > 0 for row in data["payments"])
    )
    if not has_ledger_rows:
        receipt = data.get("receipt") or {}
        receipt_items = receipt.get("items") or []
        receipt_text = str(receipt.get("raw_text") or "").strip()
        total = num(receipt.get("grand_total"), None)
        total_calculated = False
        if total is None or total <= 0:
            item_amounts = []
            for item in receipt_items:
                amount = num(item.get("amount"), None) if isinstance(item, dict) else None
                if amount is None:
                    item_amounts = []
                    break
                item_amounts.append(amount)
            if item_amounts:
                total = round(sum(item_amounts), 2)
                total_calculated = True
            else:
                subtotal = num(receipt.get("subtotal"), None)
                if subtotal is not None and subtotal > 0:
                    total = round(
                        subtotal + num(receipt.get("tax")) + num(receipt.get("service_charge")), 2)
                    total_calculated = True
        total = total or 0
        if total > 0 or receipt_items or receipt_text:
            header = data.get("header") or {}
            item_names = [
                str(item.get("item") or "").strip()
                for item in receipt_items if isinstance(item, dict) and item.get("item")
            ]
            data["payments"].append({
                "worker": "",
                "date": pdate(header.get("date")).isoformat(),
                "amount": total,
                "kind": "goods",
                "item": ", ".join(item_names)[:200] or "Receipt expense",
                "shop": str(header.get("business") or header.get("title") or "").strip(),
            })
            data["receipt_payment_added"] = True
            data["receipt_payment_needs_amount"] = total <= 0
            data["receipt_payment_total_calculated"] = total_calculated
    for row in data["entries"]:
        row["worker"] = str(row.get("worker", "")).strip()
        row["date"] = pdate(row.get("date")).isoformat()
        row["quantity"] = num(row.get("quantity"))
        row["rate"] = num(row.get("rate")) or (crop.default_rate if crop else 0)
    for row in data["payments"]:
        row["worker"] = str(row.get("worker", "")).strip()
        row["date"] = pdate(row.get("date")).isoformat()
        row["amount"] = num(row.get("amount"))
        row["kind"] = "goods" if str(row.get("kind", "")).lower() == "goods" else "cash"
        row["item"] = str(row.get("item") or "")
        row["shop"] = str(row.get("shop") or "")
    return data


# ---------- messages to workers (SMS / WhatsApp) ----------
def farm_lang(owner):
    return owner.lang if owner.lang in LANGS else "pa"


def entry_line(e, lc):
    unit = e.crop.unit if e.crop else ""
    return f"{e.date:%d/%m} {T('quantity', lc)} {qty(e.quantity)} {unit} x {money(e.rate)} = {money(e.total)}"


def payment_line(p, lc):
    label = T("cash", lc) if p.kind == "cash" else T("goods", lc)
    return f"{p.date:%d/%m} {label} {money(p.amount)}" + (f" ({p.item})" if p.item else "")


def build_sms(owner, worker, lines, lc):
    bal = worker.balance
    footer = f"{T('to_pay', lc) if bal >= 0 else T('to_take', lc)}: {money(abs(bal))}"
    return "\n".join([f"{T('app_name', lc)} - {owner.name}", f"{worker.name}:"] + lines + [footer])


def deliver(owner, worker, lines, channel="sms"):
    body = build_sms(owner, worker, lines[:14], farm_lang(owner))
    send = sms_service.send_whatsapp if channel == "whatsapp" else sms_service.send_sms
    status, detail = send(worker.phone, body)
    db.session.add(SmsLog(user_id=owner.id, worker_name=worker.name, phone=worker.phone, channel=channel,
                          body=body, status=status, detail=detail[:200]))
    db.session.commit()
    return status


def notify(worker, lines, force=False):
    """SMS the worker about newly added details (only if a phone number was entered)."""
    if not lines or not worker.phone or not (force or g.owner.sms_enabled):
        return None
    return deliver(g.owner, worker, lines, "sms")


def flash_sms(statuses):
    statuses = [s for s in statuses if s]
    if not statuses:
        return
    if "failed" in statuses:
        flash(t("sms_failed"), "error")
    elif "sent" in statuses:
        flash(t("sms_sent"), "ok")
    else:
        flash(t("sms_demo"), "info")


def lines_for(objs):
    lc = farm_lang(g.owner)
    return [entry_line(o, lc) if isinstance(o, Entry) else payment_line(o, lc) for o in objs]


def finish_touched(touched):
    """touched: {worker_id: [Entry|Payment]} -> one message per worker."""
    statuses = []
    for wid, objs in touched.items():
        statuses.append(notify(db.session.get(Worker, wid), lines_for(objs)))
    flash_sms(statuses)


def weekly_lines(worker, lc, today):
    since = today - timedelta(days=6)
    es = [e for e in worker.entries if e.date >= since]
    ps = [p for p in worker.payments if p.date >= since]
    if not es and not ps:
        return []
    per_crop = {}
    for e in es:
        k = (crop_name(e.crop, lc), e.crop.unit if e.crop else "")
        per_crop[k] = per_crop.get(k, 0) + e.quantity
    lines = [f"{T('this_week', lc)}:"]
    lines += [f"  {n}: {qty(q)} {u}" for (n, u), q in per_crop.items()]
    lines.append(f"  {T('earned', lc)}: {money(sum(e.total for e in es))}")
    lines.append(f"  {T('paid', lc)}: {money(sum(p.amount for p in ps))}")
    return lines


def run_weekly(only=None, force=False):
    """Send the weekly report to every worker with a phone number. Returns number of messages."""
    today = datetime.now(IST).date()
    owners = [only] if only else User.query.filter(User.owner_id.is_(None)).all()
    sent = 0
    for o in owners:
        if not force and (not (o.weekly_sms or o.weekly_wa) or o.last_weekly == today):
            continue
        channels = [c for c, on in (("sms", o.weekly_sms), ("whatsapp", o.weekly_wa)) if on] or ["sms"]
        lc = farm_lang(o)
        for w in Worker.query.filter_by(user_id=o.id).all():
            lines = weekly_lines(w, lc, today) if w.phone else []
            for ch in (channels if lines else []):
                deliver(o, w, lines, ch)
                sent += 1
        o.last_weekly = today
        db.session.commit()
    return sent


def weekly_loop():
    day = to_int(os.environ.get("WEEKLY_DAY"), 6)      # 0 = Monday ... 6 = Sunday
    hour = to_int(os.environ.get("WEEKLY_HOUR"), 18)   # India time
    while True:
        time.sleep(300)
        now = datetime.now(IST)
        if now.weekday() == day and now.hour >= hour:
            try:
                with app.app_context():
                    run_weekly()
            except Exception:
                app.logger.exception("weekly report failed")


def start_scheduler():
    if not os.environ.get("DISABLE_SCHEDULER"):
        threading.Thread(target=weekly_loop, daemon=True, name="weekly-reports").start()


@app.cli.command("send-weekly")
def cli_send_weekly():
    """Send weekly reports now (use from cron if you do not run the built-in scheduler)."""
    print("messages:", run_weekly())


# ---------- database setup (also upgrades an older database in place) ----------
def ensure_columns():
    insp = inspect(db.engine)
    for table in db.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name not in have:
                ddl = col.type.compile(db.engine.dialect)
                db.session.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}'))
    db.session.commit()


with app.app_context():
    db.create_all()
    ensure_columns()


# ---------- language, auth, password reset ----------
@app.route("/lang/<code>")
def set_lang(code):
    if code in LANGS:
        session["lang"] = code
        if g.user:
            g.user.lang = code
            db.session.commit()
    ref = request.referrer
    if ref and urlparse(ref).netloc == request.host:
        return redirect(ref)
    return redirect(url_for("index"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("index"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = clean_phone(request.form.get("phone"))
        password = request.form.get("password", "")
        code = request.form.get("family_code", "").strip().upper()
        owner = User.query.filter_by(invite_code=code, owner_id=None).first() if code else None
        if not name:
            flash(t("name"), "error")
        elif not phone:
            flash(t("phone_invalid"), "error")
        elif len(password) < 6:
            flash(t("password_short"), "error")
        elif User.query.filter_by(phone=phone).first():
            flash(t("phone_taken"), "error")
        elif code and not owner:
            flash(t("code_invalid"), "error")
        else:
            user = User(name=name, phone=phone, village=request.form.get("village", "").strip(),
                        password_hash=generate_password_hash(password), lang=lang(),
                        owner_id=owner.id if owner else None, invite_code=None if owner else new_code())
            db.session.add(user)
            db.session.flush()
            if not owner:
                seed_crops(user)
            db.session.commit()
            keep = lang()
            session.clear()
            session["uid"], session["lang"] = user.id, keep
            session.permanent = True
            return redirect(url_for("index"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("index"))
    if request.method == "POST":
        phone = clean_phone(request.form.get("phone"))
        user = User.query.filter_by(phone=phone).first() if phone else None
        if user and check_password_hash(user.password_hash, request.form.get("password", "")):
            session.clear()
            session["uid"], session["lang"] = user.id, user.lang or "pa"
            session.permanent = True
            return redirect(safe_next(request.args.get("next")))
        flash(t("login_failed"), "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    keep = lang()
    session.clear()
    session["lang"] = keep
    return redirect(url_for("login"))


def reset_serializer():
    return URLSafeTimedSerializer(app.config["SECRET_KEY"], salt="password-reset")


def user_from_reset_token(token):
    try:
        d = reset_serializer().loads(token, max_age=3600)      # link valid for 1 hour
    except Exception:
        return None
    u = db.session.get(User, d.get("id"))
    return u if u and u.password_hash[-10:] == d.get("h") else None   # dies once the password changes


@app.route("/forgot", methods=["GET", "POST"])
def forgot():
    if request.method == "POST":
        phone = clean_phone(request.form.get("phone"))
        user = User.query.filter_by(phone=phone).first() if phone else None
        now = datetime.utcnow()
        if user and (not user.reset_requested_at or (now - user.reset_requested_at).total_seconds() > 60):
            user.reset_requested_at = now
            db.session.commit()
            base = os.environ.get("APP_BASE_URL", "").rstrip("/") or request.host_url.rstrip("/")
            token = reset_serializer().dumps({"id": user.id, "h": user.password_hash[-10:]})
            link = base + url_for("reset_password", token=token)
            lc = user.lang if user.lang in LANGS else "pa"
            status, _ = sms_service.send_sms(user.phone, f"{T('app_name', lc)}: {T('reset_title', lc)}\n{link}")
            if status == "demo" and app.debug:         # development convenience only
                flash("DEV (SMS not set up): " + link, "info")
        flash(t("reset_sent"), "ok")                   # same answer whether or not the number exists
        return redirect(url_for("login"))
    return render_template("forgot.html")


@app.route("/reset/<token>", methods=["GET", "POST"])
def reset_password(token):
    user = user_from_reset_token(token)
    if not user:
        flash(t("reset_invalid"), "error")
        return redirect(url_for("forgot"))
    if request.method == "POST":
        pw = request.form.get("password", "")
        if len(pw) < 6:
            flash(t("password_short"), "error")
        else:
            user.password_hash = generate_password_hash(pw)
            db.session.commit()
            flash(t("reset_done"), "ok")
            return redirect(url_for("login"))
    return render_template("reset.html", token=token)


# ---------- settings, family sharing, weekly reports ----------

@app.route("/ai-status")
def ai_status():
    """Per-account AI gateway observability; metadata only, never prompts or API keys."""
    rows = (AIExecution.query.filter(
        (AIExecution.user_id == g.user.id) | (AIExecution.user_id.is_(None)))
        .order_by(AIExecution.created_at.desc()).limit(100).all())
    return render_template("ai_status.html", rows=rows,
                           provider=os.environ.get("LLM_PROVIDER", "gemini"),
                           fallbacks=os.environ.get("LLM_FALLBACKS", "").split(","),
                           is_owner=g.user.id == g.owner.id,
                           allow_tests=False,
                           provider_names=ai.PROVIDER_LABELS,
                           provider_statuses=_provider_statuses_for_page(),
                           routing=ai.provider_settings(g.owner.id))


def _provider_statuses_for_page():
    health = {row.provider: row for row in AIProviderHealth.query.all()}
    statuses = []
    for info in ai.provider_statuses(g.owner.id):
        record = health.get(info["id"])
        if not info["configured"]:
            state = "not_configured"
        elif not info["enabled"]:
            state = "disabled"
        elif not record or record.configured_model != info["model"]:
            state = "untested"
        else:
            state = record.status
        statuses.append({
            **info,
            "status": state,
            "last_checked_at": record.last_checked_at if record else None,
            "last_success_at": record.last_success_at if record else None,
            "last_latency_ms": record.last_latency_ms if record else None,
            "tested_model": record.last_model if record and record.last_checked_at else "",
            "last_error": record.last_error if record and state == "error" else "",
        })
    return statuses


@app.route("/ai-settings", methods=["GET", "POST"])
def ai_settings():
    if g.user.id != g.owner.id:
        abort(403)
    if request.method == "POST":
        if not valid_csrf_token():
            abort(400, description="Invalid or missing CSRF token.")
        mode = request.form.get("mode", "auto")
        preferred = request.form.get("preferred_provider", "")
        enabled = request.form.getlist("enabled_providers")
        fallback_order = request.form.getlist("fallback_order")
        if (mode not in ("auto", "preferred") or preferred not in ai.PROVIDERS
                or not enabled or any(provider not in ai.PROVIDERS for provider in enabled)
                or len(set(enabled)) != len(enabled)
                or len(fallback_order) != len(ai.PROVIDERS)
                or set(fallback_order) != set(ai.PROVIDERS)
                or preferred not in enabled
                or (mode == "preferred" and preferred not in enabled)):
            flash("Choose at least one enabled provider, a valid preferred provider, and all fallback priorities.", "error")
            return redirect(url_for("ai_settings"))
        row = db.session.get(AIProviderSettings, g.owner.id)
        if row is None:
            row = AIProviderSettings(owner_id=g.owner.id)
            db.session.add(row)
        row.mode = mode
        row.preferred_provider = preferred
        row.enabled_providers = json.dumps(enabled)
        row.fallback_order = json.dumps(fallback_order)
        db.session.commit()
        flash(t("saved"), "ok")
        return redirect(url_for("ai_settings"))

    return render_template(
        "ai_settings.html", is_owner=True,
        allow_tests=True,
        provider_statuses=_provider_statuses_for_page(),
        routing=ai.provider_settings(g.owner.id),
        provider_names=ai.PROVIDER_LABELS,
    )


@app.route("/api/ai/status")
def api_ai_status():
    latest = (AIExecution.query.filter(
        AIExecution.user_id == g.user.id,
        AIExecution.status.in_(("success", "fallback")))
        .order_by(AIExecution.created_at.desc()).first())
    return {
        "providers": _provider_statuses_for_page(),
        "active": ({
            "provider": latest.provider,
            "provider_name": ai.PROVIDER_LABELS.get(latest.provider, latest.provider),
            "model": latest.model,
            "latency_ms": latest.latency_ms,
            "at": latest.created_at.isoformat() if latest.created_at else None,
            "status": latest.status,
        } if latest else None),
        "routing": ai.provider_settings(g.owner.id),
    }


@app.route("/api/ai/plan", methods=["POST"])
def api_ai_plan():
    if not valid_csrf_token():
        return {"error": "Invalid or missing CSRF token."}, 400
    payload = request.get_json(silent=True) or {}
    choice = payload.get("model", "auto")
    if not isinstance(choice, str) or choice not in dict(ai.model_options(g.owner.id)):
        return {"error": "The selected model is not enabled or configured."}, 400
    override = choice if choice != "auto" else None
    try:
        return ai.route_plan("ledger_chat", payload.get("message", ""), g.owner.id, override)
    except ai.AIError as exc:
        return {"error": str(exc)}, 503


@app.route("/api/ai/test/<provider>", methods=["POST"])
def api_ai_test(provider):
    if g.user.id != g.owner.id:
        abort(403)
    if not valid_csrf_token():
        return {"error": "Invalid or missing CSRF token."}, 400
    if provider not in ai.PROVIDERS:
        abort(404)
    if not ai.provider_configured(provider):
        return {"error": "Not configured. Set this provider's local environment variables first."}, 400
    prompt = [{"parts": [{"text": "Reply with the single word OK."}]}]
    try:
        result = ai.generate_with_metadata(
            prompt, task="health_check", provider_override=provider,
            owner_id=g.owner.id, allow_fallback=False, allow_disabled=True)
    except ai.AIError as exc:
        return {"error": str(exc), "provider": provider}, 502
    return {
        "provider": result.provider,
        "provider_name": ai.PROVIDER_LABELS[result.provider],
        "model": result.model,
        "latency_ms": result.latency_ms,
        "status": "connected",
        "status_warning": result.status_warning,
    }


@app.route("/more")
def more():
    return render_template("more.html")


@app.route("/settings", methods=["GET", "POST"])
def settings():
    is_owner = g.user.id == g.owner.id
    if is_owner and not g.owner.invite_code:
        g.owner.invite_code = new_code()
        db.session.commit()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if name:
            g.user.name = name
        g.user.village = request.form.get("village", "").strip()
        if is_owner:
            g.user.sms_enabled = bool(request.form.get("sms_enabled"))
            g.user.weekly_sms = bool(request.form.get("weekly_sms"))
            g.user.weekly_wa = bool(request.form.get("weekly_wa"))
        new_pw = request.form.get("new_password", "")
        if new_pw:
            if len(new_pw) < 6:
                flash(t("password_short"), "error")
                return redirect(url_for("settings"))
            g.user.password_hash = generate_password_hash(new_pw)
        db.session.commit()
        flash(t("saved"), "ok")
        return redirect(url_for("settings"))
    members = User.query.filter_by(owner_id=g.owner.id).all() if is_owner else []
    return render_template("settings.html", sms_provider=sms_service.provider(), is_owner=is_owner,
                           members=members)


@app.route("/family/code", methods=["POST"])
def regenerate_code():
    if g.user.id == g.owner.id:
        g.user.invite_code = new_code()
        db.session.commit()
    return redirect(url_for("settings"))


@app.route("/members/<int:uid>/remove", methods=["POST"])
def remove_member(uid):
    m = db.session.get(User, uid)
    if g.user.id == g.owner.id and m and m.owner_id == g.owner.id:
        db.session.delete(m)
        db.session.commit()
    return redirect(url_for("settings"))


@app.route("/weekly/send", methods=["POST"])
def weekly_send():
    if g.user.id == g.owner.id:
        n = run_weekly(only=g.owner, force=True)
        flash(f"{t('weekly_done')}: {n}", "ok")
    return redirect(url_for("settings"))


@app.route("/sms")
def sms_history():
    logs = SmsLog.query.filter_by(user_id=g.owner.id).order_by(SmsLog.id.desc()).limit(100).all()
    return render_template("sms.html", logs=logs)


@app.route("/export.csv")
def export_csv():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["worker", "phone", "type", "date", "crop_or_kind", "quantity", "rate", "amount", "item", "shop", "settled"])
    for wk in my_workers():
        for e in wk.entries:
            w.writerow([wk.name, wk.phone, "entry", e.date, e.crop.name if e.crop else "",
                        e.quantity, e.rate, e.total, "", "", "yes" if e.settlement_id else "no"])
        for p in wk.payments:
            w.writerow([wk.name, wk.phone, "payment", p.date, p.kind, "", "", p.amount, p.item, p.shop,
                        "yes" if p.settlement_id else "no"])
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=hisaab-kitaab.csv"})


# ---------- dashboard & workers ----------
@app.route("/")
def index():
    workers = my_workers()
    totals = dict(earned=sum(w.earned for w in workers), paid=sum(w.paid for w in workers),
                  balance=sum(w.balance for w in workers))
    return render_template("index.html", workers=workers, totals=totals)


@app.route("/workers/add", methods=["POST"])
def add_worker():
    name = request.form.get("name", "").strip()
    raw_phone = request.form.get("phone", "").strip()
    phone = clean_phone(raw_phone) if raw_phone else ""
    if not name:
        return redirect(url_for("index"))
    if raw_phone and not phone:
        flash(t("phone_invalid"), "error")
        return redirect(url_for("index"))
    db.session.add(Worker(user_id=g.owner.id, name=name, phone=phone or "",
                          village=request.form.get("village", "").strip()))
    db.session.commit()
    flash(t("saved"), "ok")
    return redirect(url_for("index"))


@app.route("/workers/<int:wid>")
def worker_detail(wid):
    w = my_worker(wid)
    return render_template("worker.html", w=w, crops=my_crops(), today=date.today().isoformat())


@app.route("/workers/<int:wid>/slip")
def worker_slip(wid):
    w = my_worker(wid)
    return render_template("slip.html", w=w, entries=w.open_entries, payments=w.open_payments,
                           total_qty=w.quantity, earned=w.earned, paid=w.paid, bal=w.balance,
                           settlement=None, today=date.today().isoformat())


@app.route("/settlements/<int:sid>/slip")
def settlement_slip(sid):
    s = db.get_or_404(Settlement, sid)
    w = my_worker(s.worker_id)
    return render_template("slip.html", w=w, settlement=s, today=s.date.isoformat(),
                           entries=[e for e in w.entries if e.settlement_id == s.id],
                           payments=[p for p in w.payments if p.settlement_id == s.id],
                           total_qty=s.quantity, earned=s.earned, paid=s.paid_before + s.final_payment, bal=0)


@app.route("/workers/<int:wid>/settle", methods=["POST"])
def settle(wid):
    w = my_worker(wid)
    if not w.open_entries and not w.open_payments:
        return redirect(url_for("worker_detail", wid=w.id))
    bal, earned, paid_before, quantity = w.balance, w.earned, w.paid, w.quantity
    open_e, open_p = list(w.open_entries), list(w.open_payments)
    s = Settlement(worker_id=w.id, date=date.today(), quantity=quantity, earned=earned,
                   paid_before=paid_before, final_payment=max(bal, 0), written_off=max(-bal, 0))
    db.session.add(s)
    db.session.flush()
    if bal > 0.005:
        db.session.add(Payment(worker_id=w.id, date=date.today(), amount=round(bal, 2), kind="cash",
                               note="settlement", settlement_id=s.id))
    for row in open_e + open_p:
        row.settlement_id = s.id
    db.session.commit()
    flash(t("settled"), "ok")
    flash_sms([notify(w, [f"{T('settled', farm_lang(g.owner))}: {money(max(bal, 0))}"])])
    return redirect(url_for("settlement_slip", sid=s.id))


@app.route("/workers/<int:wid>/delete", methods=["POST"])
def delete_worker(wid):
    db.session.delete(my_worker(wid))
    db.session.commit()
    return redirect(url_for("index"))


@app.route("/workers/<int:wid>/phone", methods=["POST"])
def update_phone(wid):
    w = my_worker(wid)
    raw = request.form.get("phone", "").strip()
    phone = clean_phone(raw) if raw else ""
    if raw and not phone:
        flash(t("phone_invalid"), "error")
    else:
        w.phone = phone or ""
        db.session.commit()
        flash(t("saved"), "ok")
    return redirect(url_for("worker_detail", wid=w.id))


@app.route("/workers/<int:wid>/entry", methods=["POST"])
def add_entry(wid):
    w = my_worker(wid)
    crop = my_crop(request.form.get("crop_id"))
    e = Entry(worker_id=w.id, crop_id=crop.id if crop else None, date=pdate(request.form.get("date")),
              quantity=num(request.form.get("quantity")),
              rate=num(request.form.get("rate"), crop.default_rate if crop else 0))
    db.session.add(e)
    db.session.commit()
    flash_sms([notify(w, lines_for([e]))])
    return redirect(url_for("worker_detail", wid=w.id))


@app.route("/workers/<int:wid>/payment", methods=["POST"])
def add_payment(wid):
    w = my_worker(wid)
    p = Payment(worker_id=w.id, date=pdate(request.form.get("date")), amount=num(request.form.get("amount")),
                kind="goods" if request.form.get("kind") == "goods" else "cash",
                shop=request.form.get("shop", "").strip(), item=request.form.get("item", "").strip())
    db.session.add(p)
    db.session.commit()
    flash_sms([notify(w, lines_for([p]))])
    return redirect(url_for("worker_detail", wid=w.id))


@app.route("/entry/<int:eid>/delete", methods=["POST"])
def delete_entry(eid):
    e = db.get_or_404(Entry, eid)
    w = my_worker(e.worker_id)
    db.session.delete(e)
    db.session.commit()
    return redirect(url_for("worker_detail", wid=w.id))


@app.route("/payment/<int:pid>/delete", methods=["POST"])
def delete_payment(pid):
    p = db.get_or_404(Payment, pid)
    w = my_worker(p.worker_id)
    db.session.delete(p)
    db.session.commit()
    return redirect(url_for("worker_detail", wid=w.id))


# ---------- team entry (many workers on one screen) ----------
@app.route("/team", methods=["GET", "POST"])
def team():
    workers = my_workers()
    if request.method == "GET":
        return render_template("team.html", workers=workers, crops=my_crops(), today=date.today().isoformat())
    crop = my_crop(request.form.get("crop_id"))
    d = pdate(request.form.get("date"))
    rate = num(request.form.get("rate"), crop.default_rate if crop else 0)
    touched = {}
    for w in workers:
        q, cash = num(request.form.get(f"q_{w.id}")), num(request.form.get(f"c_{w.id}"))
        if q > 0:
            e = Entry(worker_id=w.id, crop_id=crop.id if crop else None, date=d, quantity=q, rate=rate)
            db.session.add(e)
            touched.setdefault(w.id, []).append(e)
        if cash > 0:
            p = Payment(worker_id=w.id, date=d, amount=cash, kind="cash")
            db.session.add(p)
            touched.setdefault(w.id, []).append(p)
    db.session.commit()
    flash(t("saved") if touched else t("no_data"), "ok" if touched else "error")
    finish_touched(touched)
    return redirect(url_for("index"))


# ---------- crops ----------
@app.route("/crops", methods=["GET", "POST"])
def crops():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if name:
            db.session.add(Crop(user_id=g.owner.id, name=name, unit=request.form.get("unit", "kg").strip() or "kg",
                                default_rate=num(request.form.get("rate"))))
            db.session.commit()
            flash(t("saved"), "ok")
        return redirect(url_for("crops"))
    return render_template("crops.html", crops=my_crops())


@app.route("/crops/<int:cid>/update", methods=["POST"])
def update_crop(cid):
    c = my_crop(cid) or abort(404)
    c.default_rate = num(request.form.get("rate"), c.default_rate)
    c.unit = request.form.get("unit", c.unit).strip() or c.unit
    db.session.commit()
    flash(t("saved"), "ok")
    return redirect(url_for("crops"))


@app.route("/crops/<int:cid>/delete", methods=["POST"])
def delete_crop(cid):
    c = my_crop(cid) or abort(404)
    Entry.query.filter_by(crop_id=c.id).update({"crop_id": None})
    db.session.delete(c)
    db.session.commit()
    return redirect(url_for("crops"))


# ---------- charts & reports ----------
@app.route("/charts")
def charts():
    period = request.args.get("p", "month")
    today = date.today()
    start = {"week": today - timedelta(days=6), "month": today.replace(day=1)}.get(period)
    if period not in ("week", "month", "all"):
        period = "month"
    crops_list = my_crops()
    by_id = {c.id: c for c in crops_list}
    q = Entry.query.join(Worker).filter(Worker.user_id == g.owner.id)
    if start:
        q = q.filter(Entry.date >= start)
    entries = q.all()

    crop_id = request.args.get("crop", type=int)
    if not crop_id and entries:
        counts = {}
        for e in entries:
            counts[e.crop_id] = counts.get(e.crop_id, 0) + 1
        crop_id = max(counts, key=counts.get)
    sel = by_id.get(crop_id) or (crops_list[0] if crops_list else None)

    per_worker = {}
    for e in entries:
        if sel and e.crop_id == sel.id:
            per_worker[e.worker.name] = per_worker.get(e.worker.name, 0) + e.quantity
    top = sorted(per_worker.items(), key=lambda x: -x[1])[:10]
    top_max = top[0][1] if top else 1

    per_crop = {}
    for e in entries:
        per_crop[e.crop_id] = per_crop.get(e.crop_id, 0) + e.total
    crop_rows = sorted(((crop_name(by_id.get(k)) or "-", v) for k, v in per_crop.items()), key=lambda x: -x[1])
    crop_max = crop_rows[0][1] if crop_rows else 1

    weeks = [{"label": f"{today - timedelta(days=7 * i + 6):%d/%m}", "cash": 0.0, "goods": 0.0} for i in range(7, -1, -1)]
    pays = (Payment.query.join(Worker).filter(Worker.user_id == g.owner.id,
                                              Payment.date >= today - timedelta(days=55)).all())
    for p in pays:
        i = (today - p.date).days // 7
        if 0 <= i <= 7 and p.amount > 0:
            weeks[7 - i][p.kind if p.kind in ("cash", "goods") else "cash"] += p.amount
    week_max = max([w["cash"] + w["goods"] for w in weeks] + [1])
    for w in weeks:
        w["total"] = w["cash"] + w["goods"]
        w["h"] = round(w["total"] / week_max * 100)
        w["cash_pct"] = round(w["cash"] / w["total"] * 100) if w["total"] else 0
    return render_template("charts.html", period=period, crops=crops_list, sel=sel, top=top, top_max=top_max,
                           crop_rows=crop_rows, crop_max=crop_max, weeks=weeks)


@app.route("/report")
def report():
    return render_template("report.html", workers=my_workers(), today=date.today().isoformat())


# ---------- notebook photo scan ----------
@app.route("/scan", methods=["GET", "POST"])
def scan():
    if request.method == "GET":
        return render_template("scan.html", crops=my_crops())
    f = request.files.get("photo")
    if not f or not f.filename:
        flash(t("scan_choose_photo"), "error")
        return redirect(url_for("scan"))
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in ALLOWED or not (f.mimetype or "").lower().startswith("image/"):
        flash(t("scan_bad_type"), "error")
        return redirect(url_for("scan"))
    filename = secure_filename(f"{uuid.uuid4().hex}{ext}")
    path = os.path.join(UPLOAD_DIR, filename)
    f.save(path)
    crop = my_crop(request.form.get("crop_id"))
    try:
        data = scan_service.extract_from_image(path)
    except ai.AIError as e:
        flash(str(e), "error")
        return redirect(url_for("scan"))
    normalize(data, crop)
    known = my_workers()
    known_name_ids = {}
    for worker in known:
        known_name_ids.setdefault(worker.name.lower(), worker.id)
    return render_template("scan_review.html", data=data, image=filename, crop=crop,
                           back_url=url_for("scan"), transcript=None, known=known,
                           known_name_ids=known_name_ids)


@app.route("/scan/confirm", methods=["POST"])
def scan_confirm():
    f = request.form
    crop = my_crop(f.get("crop_id"))
    touched = {}
    for choice, new_name, d, q, r in zip(
            f.getlist("e_worker"), f.getlist("e_worker_new"), f.getlist("e_date"),
            f.getlist("e_qty"), f.getlist("e_rate")):
        if num(q) <= 0:
            continue
        w = scan_worker_selection(choice, new_name)
        if not w:
            abort(400, description="Choose a person for each entry with a quantity.")
        e = Entry(worker_id=w.id, crop_id=crop.id if crop else None, date=pdate(d), quantity=num(q),
                  rate=num(r, crop.default_rate if crop else 0))
        db.session.add(e)
        touched.setdefault(w.id, []).append(e)
    for choice, new_name, d, a, k, item, shop in zip(
            f.getlist("p_worker"), f.getlist("p_worker_new"), f.getlist("p_date"),
            f.getlist("p_amount"), f.getlist("p_kind"), f.getlist("p_item"), f.getlist("p_shop")):
        if num(a) <= 0:
            continue
        w = scan_worker_selection(choice, new_name)
        if not w:
            abort(400, description="Choose a person for each payment with an amount.")
        p = Payment(worker_id=w.id, date=pdate(d), amount=num(a), kind="goods" if k == "goods" else "cash",
                    item=item.strip(), shop=shop.strip())
        db.session.add(p)
        touched.setdefault(w.id, []).append(p)
    db.session.commit()
    flash(t("saved") if touched else t("no_data"), "ok" if touched else "error")
    finish_touched(touched)
    return redirect(url_for("index"))


# ---------- voice entry & chat ----------
@app.route("/voice/transcribe", methods=["POST"])
def voice_transcribe():
    """Receive a short browser audio recording and return its transcript."""
    f = request.files.get("audio")
    if not f or not f.filename:
        return {"error": t("mic_empty")}, 400
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in AUDIO_ALLOWED:
        return {"error": t("mic_bad_type")}, 400
    raw = f.read(10 * 1024 * 1024 + 1)
    if not raw or len(raw) > 10 * 1024 * 1024:
        return {"error": t("mic_too_large")}, 400
    # Audio transcription is handled by Gemini multimodal input.
    if not ai.provider_configured("gemini"):
        return {"error": "Configure GEMINI_API_KEY and check GEMINI_MODEL for microphone audio transcription."}, 503
    filename = secure_filename(f"{uuid.uuid4().hex}{ext}")
    path = os.path.join(UPLOAD_DIR, filename)
    try:
        with open(path, "wb") as out:
            out.write(raw)
        mime = (f.mimetype or "audio/webm").split(";")[0].strip().lower()
        if mime not in {"audio/webm", "audio/mp4", "audio/ogg", "audio/wav", "audio/x-wav", "audio/mpeg"}:
            mime = {".m4a": "audio/mp4", ".mp4": "audio/mp4", ".ogg": "audio/ogg", ".wav": "audio/wav"}.get(ext, "audio/webm")
        language = str(request.form.get("language", "Punjabi"))[:50]
        transcript = voice_service.transcribe_audio(path, mime, language)
        return {"transcript": transcript}
    except ai.AIError as exc:
        return {"error": str(exc)}, 502
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


@app.route("/chat")
def chat():
    return render_template("chat.html", model_options=ai.model_options())


@app.route("/api/chat", methods=["POST"])
def api_chat():
    if not valid_csrf_token():
        return {"error": "Invalid or missing CSRF token."}, 400
    payload = request.get_json(silent=True) or {}
    message = str(payload.get("message", "")).strip()
    if not message:
        return {"error": "empty"}, 400
    model_choice = payload.get("model", "auto")
    if not isinstance(model_choice, str) or model_choice not in dict(ai.model_options()):
        return {"error": "The selected model is not enabled or configured."}, 400
    planned_provider = payload.get("planned_provider")
    if planned_provider is not None:
        if not isinstance(planned_provider, str) or planned_provider not in ai.PROVIDERS:
            return {"error": "Invalid planned provider."}, 400
        try:
            plan = ai.route_plan(
                "ledger_chat", message, g.owner.id,
                model_choice if model_choice != "auto" else None)
        except ai.AIError as exc:
            return {"error": str(exc)}, 503
        if planned_provider != plan["provider"]:
            return {"error": "AI routing changed. Please send your message again."}, 409
    try:
        result = chat_service.answer(
            message, payload.get("history"), lang(), g.owner.id, model_choice, planned_provider)
    except ai.AIError as e:
        return {"error": str(e)}, 502
    return {
        "reply": result.text,
        "provider": result.provider,
        "provider_name": ai.PROVIDER_LABELS[result.provider],
        "model": result.model,
        "latency_ms": result.latency_ms,
        "fallback_used": result.fallback_used,
        "fallback_from": result.fallback_from,
        "fallback_from_names": [ai.PROVIDER_LABELS[p] for p in result.fallback_from],
        "status_warning": result.status_warning,
    }


# ---------- offline mode (PWA) ----------
@app.route("/sw.js")
def service_worker():
    resp = send_from_directory(STATIC_DIR, "sw.js", mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/manifest.json")
def manifest():
    return send_from_directory(STATIC_DIR, "manifest.json", mimetype="application/manifest+json")


@app.route("/offline")
def offline():
    return render_template("offline.html")


@app.route("/api/bootstrap")
def api_bootstrap():
    return {"workers": [{"id": w.id, "name": w.name} for w in my_workers()],
            "crops": [{"id": c.id, "name": crop_name(c), "unit": c.unit, "rate": c.default_rate} for c in my_crops()]}


@app.route("/api/sync", methods=["POST"])
def api_sync():
    """Receives entries typed while offline. Each has a client id so retries never create duplicates."""
    items = (request.get_json(silent=True) or {}).get("items") or []
    done, saved, touched = [], 0, {}
    for it in items[:500]:
        iid = str(it.get("id") or "")[:40]
        w = db.session.get(Worker, to_int(it.get("worker_id")))
        if not iid:
            continue
        if not w or w.user_id != g.owner.id or it.get("type") not in ("entry", "payment"):
            done.append(iid)                       # nothing to retry (worker removed / bad item)
            continue
        model = Entry if it["type"] == "entry" else Payment
        if model.query.join(Worker).filter(Worker.user_id == g.owner.id, model.client_id == iid).first():
            done.append(iid)
            continue
        if it["type"] == "entry":
            crop = my_crop(it.get("crop_id"))
            row = Entry(worker_id=w.id, crop_id=crop.id if crop else None, date=pdate(it.get("date")),
                        quantity=num(it.get("quantity")), rate=num(it.get("rate"), crop.default_rate if crop else 0),
                        client_id=iid)
        else:
            row = Payment(worker_id=w.id, date=pdate(it.get("date")), amount=num(it.get("amount")),
                          kind="goods" if it.get("kind") == "goods" else "cash",
                          item=str(it.get("item") or "")[:200], shop=str(it.get("shop") or "")[:120], client_id=iid)
        db.session.add(row)
        touched.setdefault(w.id, []).append(row)
        done.append(iid)
        saved += 1
    db.session.commit()
    for wid, objs in touched.items():
        notify(db.session.get(Worker, wid), lines_for(objs))
    return {"done": done, "saved": saved}


if __name__ == "__main__":
    if not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        start_scheduler()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 3000)), debug=True)
