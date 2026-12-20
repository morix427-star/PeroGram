import os
import secrets
import hashlib
import hmac
import base64
import json
import time
from datetime import datetime, timezone
from typing import Optional
import re

from fastapi import FastAPI, Depends, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pathlib import Path
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, String, Integer, Boolean, DateTime, Text, select, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker, Session
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import SessionPasswordNeededError, PhoneCodeInvalidError, PhoneCodeExpiredError, PasswordHashInvalidError

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./perogram.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    password_salt: Mapped[str] = mapped_column(String(64))
    password_hash: Mapped[str] = mapped_column(String(128))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    premium: Mapped[bool] = mapped_column(Boolean, default=False)
    gram_balance: Mapped[int] = mapped_column(Integer, default=0)
    stars_balance: Mapped[int] = mapped_column(Integer, default=0)
    anonymous_number: Mapped[Optional[str]] = mapped_column(String(16), unique=True, nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(20), unique=True, index=True, nullable=True)
    telegram_user_id: Mapped[Optional[int]] = mapped_column(Integer, unique=True, index=True, nullable=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class TelegramLinkCode(Base):
    __tablename__ = "telegram_link_codes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class GiftCatalogItem(Base):
    __tablename__ = "gift_catalog"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), index=True)
    gift_key: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    price_stars: Mapped[int] = mapped_column(Integer)
    stock: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class PeroGramAdminWallet(Base):
    __tablename__ = "perogram_admin_wallet"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stars_balance: Mapped[int] = mapped_column(Integer, default=0)


class ReceivedGift(Base):
    __tablename__ = "received_gifts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    recipient_id: Mapped[int] = mapped_column(Integer, index=True)
    sender_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    gift_name: Mapped[str] = mapped_column(String(80))
    gift_key: Mapped[str] = mapped_column(String(80))
    price_stars: Mapped[int] = mapped_column(Integer, default=0)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class PhoneVerification(BaseModel):
    phone: str = Field(min_length=8, max_length=20, pattern=r"^\+[1-9][0-9]{7,14}$")

class PhoneCodeBody(BaseModel):
    phone: str = Field(min_length=8, max_length=20, pattern=r"^\+[1-9][0-9]{7,14}$")
    code: str = Field(min_length=3, max_length=12)

class PhonePasswordBody(BaseModel):
    phone: str = Field(min_length=8, max_length=20, pattern=r"^\+[1-9][0-9]{7,14}$")
    password: str = Field(min_length=1, max_length=256)

class LinkExistingAccountBody(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    phone: str = Field(min_length=8, max_length=20, pattern=r"^\+[1-9][0-9]{7,14}$")
    phone_verification_token: str = Field(min_length=20, max_length=512)

class AdminTelegramAuth(Base):
    __tablename__ = "admin_telegram_auth"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    phone: Mapped[str] = mapped_column(String(32))
    session_string: Mapped[str] = mapped_column(Text)
    phone_code_hash: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    authorized: Mapped[bool] = mapped_column(Boolean, default=False)

Base.metadata.create_all(bind=engine)
if "telegram_user_id" not in {column["name"] for column in inspect(engine).get_columns("users")}:
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE users ADD COLUMN telegram_user_id INTEGER"))
with engine.begin() as connection:
    connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_telegram_user_id ON users (telegram_user_id)"))
if "phone" not in {column["name"] for column in inspect(engine).get_columns("users")}:
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE users ADD COLUMN phone VARCHAR(20)"))
with engine.begin() as connection:
    connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_phone ON users (phone)"))
if "anonymous_number" not in {column["name"] for column in inspect(engine).get_columns("users")}:
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE users ADD COLUMN anonymous_number VARCHAR(16)"))
if "verified" not in {column["name"] for column in inspect(engine).get_columns("users")}:
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE users ADD COLUMN verified BOOLEAN NOT NULL DEFAULT FALSE"))
# Upgrade databases created by earlier versions without deleting existing balances.
if "stars_balance" not in {column["name"] for column in inspect(engine).get_columns("users")}:
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE users ADD COLUMN stars_balance INTEGER NOT NULL DEFAULT 0"))
_gift_columns = {column["name"] for column in inspect(engine).get_columns("received_gifts")}
with engine.begin() as connection:
    if "sender_id" not in _gift_columns:
        connection.execute(text("ALTER TABLE received_gifts ADD COLUMN sender_id INTEGER"))
    if "price_stars" not in _gift_columns:
        connection.execute(text("ALTER TABLE received_gifts ADD COLUMN price_stars INTEGER NOT NULL DEFAULT 0"))

app = FastAPI(title="PeroGram API", version="1.1.0")

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

PHONE_PENDING = {}
PHONE_RATE_LIMIT = {}
TELEGRAM_LINK_ATTEMPTS = {}

def issue_phone_proof(phone: str) -> str:
    secret = os.getenv("ADMIN_API_KEY", "")
    if len(secret) < 32:
        raise HTTPException(status_code=503, detail="Phone verification signing secret is not configured")
    payload = base64.urlsafe_b64encode(json.dumps({"phone": phone, "exp": int(time.time()) + 600, "nonce": secrets.token_urlsafe(12)}, separators=(",", ":")).encode()).decode().rstrip("=")
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return payload + "." + signature

def read_phone_proof(token: str) -> str:
    secret = os.getenv("ADMIN_API_KEY", "")
    try:
        payload, signature = token.rsplit(".", 1)
        expected = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
        if len(secret) < 32 or not hmac.compare_digest(signature, expected):
            raise ValueError()
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        phone = str(data["phone"])
        if int(data.get("exp", 0)) < int(time.time()) or not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
            raise ValueError()
        return phone
    except Exception:
        raise HTTPException(status_code=400, detail="Phone verification token is invalid or expired")

def telegram_phone_credentials():
    api_id = os.getenv("TELEGRAM_API_ID", "").strip()
    api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
    if not api_id.isdigit() or not api_hash:
        raise HTTPException(status_code=503, detail="Telegram API credentials are not configured in Render")
    return int(api_id), api_hash

def check_phone_rate_limit(request: Request, phone: str):
    now = time.time()
    ip = request.client.host if request.client else "unknown"
    key = ip + ":" + phone
    attempts = [stamp for stamp in PHONE_RATE_LIMIT.get(key, []) if now - stamp < 3600]
    if attempts and now - attempts[-1] < 60:
        raise HTTPException(status_code=429, detail="Wait one minute before requesting another Telegram code")
    if len(attempts) >= 5:
        raise HTTPException(status_code=429, detail="Too many code requests. Try again later")
    attempts.append(now)
    PHONE_RATE_LIMIT[key] = attempts

def password_digest(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1).hex()

class RegisterBody(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    password: str = Field(min_length=8, max_length=128)
    phone: Optional[str] = Field(default=None, min_length=8, max_length=20, pattern=r"^\+[1-9][0-9]{7,14}$")
    phone_verification_token: Optional[str] = Field(default=None, min_length=20, max_length=512)

class LoginBody(BaseModel):
    username: str
    password: str

class AdminUpdateBody(BaseModel):
    premium: Optional[bool] = None
    gram_delta: Optional[int] = Field(default=None, ge=-1000000, le=1000000)
    stars_delta: Optional[int] = Field(default=None, ge=-1000000, le=1000000)


class AnonymousNumberBody(BaseModel):
    number: Optional[str] = Field(default=None, max_length=16)


class VerificationBody(BaseModel):
    verified: bool


class GiftCreateBody(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    gift_key: str = Field(min_length=2, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    price_stars: int = Field(ge=1, le=10000000)
    stock: int = Field(ge=0, le=10000000)

class WalletCreditBody(BaseModel):
    amount: int = Field(gt=0, le=100000000)


class GiftSendBody(BaseModel):
    username: str = Field(min_length=1, max_length=33)
    gift_key: str = Field(min_length=2, max_length=80)


class GiftUpdateBody(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=80)
    price_stars: Optional[int] = Field(default=None, ge=1, le=10000000)
    stock: Optional[int] = Field(default=None, ge=0, le=10000000)
    active: Optional[bool] = None

def public_gift(gift: GiftCatalogItem):
    return {"id": gift.id, "name": gift.name, "gift_key": gift.gift_key,
            "price_stars": gift.price_stars, "stock": gift.stock,
            "active": gift.active,
            "created_at": gift.created_at.isoformat() if gift.created_at else None}

class AdminBulkBody(BaseModel):
    premium: Optional[bool] = None
    gram_delta: Optional[int] = Field(default=None, ge=-1000000, le=1000000)
    stars_delta: Optional[int] = Field(default=None, ge=-1000000, le=1000000)

    def has_action(self):
        return self.premium is not None or self.gram_delta is not None or self.stars_delta is not None

def public_user(user: User):
    return {
        "id": user.id,
        "username": user.username,
        "premium": user.premium,
        "gram_balance": user.gram_balance,
        "stars_balance": user.stars_balance,
        "anonymous_number": user.anonymous_number,
        "phone_verified": bool(user.phone),
        "verified": bool(user.verified),
        "active": user.active,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }

def make_admin_token(telegram_user_id: int) -> str:
    secret = os.getenv("ADMIN_API_KEY", "")
    if len(secret) < 32:
        raise HTTPException(status_code=503, detail="Admin token signing secret is not configured")
    payload = base64.urlsafe_b64encode(json.dumps({"uid": telegram_user_id, "exp": int(time.time()) + 8 * 60 * 60}, separators=(",", ":")).encode()).decode().rstrip("=")
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return payload + "." + signature

def require_admin(authorization: str = Header(default=""), x_admin_key: str = Header(default="")):
    expected = os.getenv("ADMIN_API_KEY", "")
    allowed_admin_id = os.getenv("TELEGRAM_ADMIN_ID", "").strip()
    # Legacy key remains for the existing web admin; never embed it in an APK.
    if len(expected) >= 32 and hmac.compare_digest(x_admin_key, expected):
        return True
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token or "." not in token:
        raise HTTPException(status_code=401, detail="Telegram admin login required")
    payload, signature = token.rsplit(".", 1)
    actual = hmac.new(expected.encode(), payload.encode(), hashlib.sha256).hexdigest()
    if len(expected) < 32 or not hmac.compare_digest(signature, actual):
        raise HTTPException(status_code=401, detail="Invalid admin token")
    try:
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if int(data.get("exp", 0)) < int(time.time()) or not int(data.get("uid", 0)):
            raise ValueError()
        if not allowed_admin_id.isdigit() or int(data["uid"]) != int(allowed_admin_id):
            raise ValueError()
    except Exception:
        raise HTTPException(status_code=401, detail="Admin token expired or invalid")
    return True

def current_user(authorization: str = Header(default=""), db: Session = Depends(get_db)):
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Bearer token required")
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    user = db.scalar(select(User).where(User.token_hash == token_hash))
    if not user or not user.active:
        raise HTTPException(status_code=401, detail="Invalid or disabled account")
    return user

@app.get("/")
def root():
    return {"service": "PeroGram API", "status": "ok", "docs": "/docs"}

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/auth/register")
def register(body: RegisterBody, db: Session = Depends(get_db)):
    username = body.username.lower()
    if db.scalar(select(User).where(User.username == username)):
        raise HTTPException(status_code=409, detail="Username already exists")
    verified_phone = None
    if body.phone or body.phone_verification_token:
        if not body.phone or not body.phone_verification_token:
            raise HTTPException(status_code=400, detail="Both phone and phone verification token are required")
        verified_phone = read_phone_proof(body.phone_verification_token)
        if verified_phone != body.phone:
            raise HTTPException(status_code=400, detail="Verified phone does not match the submitted phone")
        if db.scalar(select(User).where(User.phone == verified_phone)):
            raise HTTPException(status_code=409, detail="This phone number is already registered")
    salt = secrets.token_bytes(16)
    token = secrets.token_urlsafe(32)
    user = User(
        username=username,
        password_salt=salt.hex(),
        password_hash=password_digest(body.password, salt),
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        phone=verified_phone,
        gram_balance=10,
        stars_balance=1000,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"user": public_user(user), "access_token": token, "token_type": "bearer"}

@app.post("/auth/link-existing")
def link_existing_account(
    body: LinkExistingAccountBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Attach a separately verified phone to the authenticated PeroGram account."""
    username = body.username.strip().lower()
    if username != user.username.lower():
        raise HTTPException(status_code=403, detail="You can only link a phone to the account you are signed in to")
    verified_phone = read_phone_proof(body.phone_verification_token)
    if verified_phone != body.phone:
        raise HTTPException(status_code=400, detail="Verified phone does not match the submitted phone")
    phone_owner = db.scalar(select(User).where(User.phone == verified_phone))
    if phone_owner and phone_owner.id != user.id:
        raise HTTPException(status_code=409, detail="This phone number is already linked to another PeroGram account")
    if user.phone and user.phone != verified_phone:
        raise HTTPException(status_code=409, detail="This PeroGram account already has another verified phone")
    user.phone = verified_phone
    db.commit()
    db.refresh(user)
    return {"ok": True, "user": public_user(user), "linked": True}



class TelegramLinkConfirmBody(BaseModel):
    code: str = Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")
    telegram_user_id: int = Field(gt=0)
    telegram_username: Optional[str] = Field(default=None, max_length=64)


def require_telegram_bot(authorization: str = Header(default="")):
    expected = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    scheme, _, supplied = authorization.partition(" ")
    if not expected or scheme.lower() != "bearer" or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Telegram bot authentication failed")
    return True


@app.post("/auth/telegram/link-code")
def create_telegram_link_code(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.telegram_user_id:
        raise HTTPException(status_code=409, detail="A Telegram account is already linked")
    now = datetime.now(timezone.utc)
    db.query(TelegramLinkCode).filter(
        TelegramLinkCode.user_id == user.id,
        TelegramLinkCode.used_at.is_(None)
    ).delete(synchronize_session=False)
    code = f"{secrets.randbelow(1000000):06d}"
    row = TelegramLinkCode(
        user_id=user.id,
        code_hash=hashlib.sha256(code.encode("ascii")).hexdigest(),
        expires_at=datetime.fromtimestamp(time.time() + 300, timezone.utc),
    )
    db.add(row)
    db.commit()
    return {"code": code, "expires_in": 300, "bot_username": os.getenv("TELEGRAM_BOT_USERNAME", "peronumber").lstrip("@")}


@app.get("/auth/telegram/status")
def telegram_link_status(user: User = Depends(current_user)):
    return {"linked": bool(user.telegram_user_id)}


@app.post("/internal/telegram/confirm-code")
def confirm_telegram_link(body: TelegramLinkConfirmBody, _bot=Depends(require_telegram_bot), db: Session = Depends(get_db)):
    now_ts = time.time()
    attempts = [stamp for stamp in TELEGRAM_LINK_ATTEMPTS.get(body.telegram_user_id, []) if now_ts - stamp < 600]
    if len(attempts) >= 5:
        raise HTTPException(status_code=429, detail="Too many attempts. Try again in ten minutes")
    attempts.append(now_ts)
    TELEGRAM_LINK_ATTEMPTS[body.telegram_user_id] = attempts
    digest = hashlib.sha256(body.code.encode("ascii")).hexdigest()
    row = db.scalar(select(TelegramLinkCode).where(TelegramLinkCode.code_hash == digest).with_for_update())
    now = datetime.now(timezone.utc)
    if not row or row.used_at is not None:
        raise HTTPException(status_code=400, detail="Code is invalid or already used")
    expiry = row.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if expiry <= now:
        raise HTTPException(status_code=400, detail="Code has expired")
    user = db.get(User, row.user_id)
    if not user or not user.active:
        raise HTTPException(status_code=404, detail="PeroGram account is unavailable")
    if user.telegram_user_id and user.telegram_user_id != body.telegram_user_id:
        raise HTTPException(status_code=409, detail="This PeroGram account is already linked")
    other = db.scalar(select(User).where(User.telegram_user_id == body.telegram_user_id))
    if other and other.id != user.id:
        raise HTTPException(status_code=409, detail="This Telegram account is already linked to another PeroGram account")
    user.telegram_user_id = body.telegram_user_id
    row.used_at = now
    TELEGRAM_LINK_ATTEMPTS.pop(body.telegram_user_id, None)
    db.commit()
    return {"ok": True, "username": user.username}

@app.post("/auth/login")
def login(body: LoginBody, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == body.username.lower()))
    if not user or not user.active:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    candidate = password_digest(body.password, bytes.fromhex(user.password_salt))
    if not hmac.compare_digest(candidate, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    token = secrets.token_urlsafe(32)
    user.token_hash = hashlib.sha256(token.encode()).hexdigest()
    db.commit()
    return {"user": public_user(user), "access_token": token, "token_type": "bearer"}

def gift_history_for(user_id: int, db: Session):
    received = db.scalars(select(ReceivedGift).where(ReceivedGift.recipient_id == user_id).order_by(ReceivedGift.id.desc())).all()
    sent = db.scalars(select(ReceivedGift).where(ReceivedGift.sender_id == user_id).order_by(ReceivedGift.id.desc())).all()
    def serialize(gift, other_id, other_label):
        other = db.get(User, other_id) if other_id else None
        return {"id": gift.id, "name": gift.gift_name, "gift_key": gift.gift_key,
                "price_stars": gift.price_stars, other_label: other.username if other else "PeroGram",
                "sent_at": gift.sent_at.isoformat() if gift.sent_at else None}
    return {"received_gifts": [serialize(g, g.sender_id, "from_username") for g in received],
            "sent_gifts": [serialize(g, g.recipient_id, "to_username") for g in sent]}

@app.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {**public_user(user), **gift_history_for(user.id, db)}

@app.get("/users/{username}/profile")
def user_profile(username: str, db: Session = Depends(get_db)):
    normalized = username.strip().lstrip("@").lower()
    user = db.scalar(select(User).where(User.username == normalized, User.active == True))
    if not user:
        raise HTTPException(status_code=404, detail="PeroGram user not found")
    return {**public_user(user), **gift_history_for(user.id, db)}

def get_admin_auth(db: Session) -> AdminTelegramAuth:
    row = db.get(AdminTelegramAuth, 1)
    if not row:
        raise HTTPException(status_code=400, detail="Request a Telegram login code first")
    return row

def telegram_credentials():
    api_id = os.getenv("TELEGRAM_API_ID", "")
    api_hash = os.getenv("TELEGRAM_API_HASH", "")
    phone = os.getenv("TELEGRAM_ADMIN_PHONE", "")
    admin_id = os.getenv("TELEGRAM_ADMIN_ID", "").strip()
    if not api_id.isdigit() or not api_hash or not phone or not admin_id.isdigit():
        raise HTTPException(status_code=503, detail="Telegram API credentials, admin phone, or TELEGRAM_ADMIN_ID are not configured in Render")
    return int(api_id), api_hash, phone, int(admin_id)

@app.post("/auth/phone/request-code")
async def request_phone_code(body: PhoneVerification, request: Request):
    phone = body.phone
    check_phone_rate_limit(request, phone)
    api_id, api_hash = telegram_phone_credentials()
    client = TelegramClient(StringSession(), api_id, api_hash)
    try:
        await client.connect()
        sent = await client.send_code_request(phone)
        PHONE_PENDING[phone] = {"session": client.session.save(), "phone_code_hash": sent.phone_code_hash, "expires": time.time() + 600, "attempts": 0}
        return {"ok": True, "message": "Telegram code sent. Check the official Telegram service chat."}
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Telegram could not send the code: " + type(exc).__name__)
    finally:
        await client.disconnect()

async def complete_phone_verification(phone: str, code: Optional[str] = None, password: Optional[str] = None):
    pending = PHONE_PENDING.get(phone)
    if not pending or pending["expires"] < time.time():
        PHONE_PENDING.pop(phone, None)
        raise HTTPException(status_code=400, detail="Code request expired. Request a new code")
    pending["attempts"] += 1
    if pending["attempts"] > 5:
        PHONE_PENDING.pop(phone, None)
        raise HTTPException(status_code=429, detail="Too many verification attempts. Request a new code")
    api_id, api_hash = telegram_phone_credentials()
    client = TelegramClient(StringSession(pending["session"]), api_id, api_hash)
    try:
        await client.connect()
        try:
            if password is not None:
                await client.sign_in(password=password)
            else:
                await client.sign_in(phone=phone, code=code, phone_code_hash=pending["phone_code_hash"])
        except SessionPasswordNeededError:
            pending["session"] = client.session.save()
            return {"ok": False, "password_required": True, "message": "Telegram two-step verification password is required"}
        me = await client.get_me()
        if not me or not getattr(me, "phone", None) or ("+" + me.phone) != phone:
            PHONE_PENDING.pop(phone, None)
            raise HTTPException(status_code=403, detail="The Telegram account phone does not match")
        proof = issue_phone_proof(phone)
        PHONE_PENDING.pop(phone, None)
        return {"ok": True, "phone": phone, "phone_verification_token": proof, "expires_in": 600}
    except (PhoneCodeInvalidError, PhoneCodeExpiredError):
        raise HTTPException(status_code=400, detail="Telegram code is invalid or expired")
    except PasswordHashInvalidError:
        raise HTTPException(status_code=400, detail="Telegram two-step verification password is incorrect")
    finally:
        await client.disconnect()

@app.post("/auth/phone/verify-code")
async def verify_phone_code(body: PhoneCodeBody):
    code = body.code.strip().replace(" ", "")
    if not code.isdigit():
        raise HTTPException(status_code=422, detail="Telegram code must contain digits only")
    return await complete_phone_verification(body.phone, code=code)

@app.post("/auth/phone/verify-password")
async def verify_phone_password(body: PhonePasswordBody):
    return await complete_phone_verification(body.phone, password=body.password)

@app.post("/admin/auth/device")
def admin_device_auth(body: dict):
    # Convenience sign-in for the owner account inside the PeroGram client.
    # This checks the claimed Telegram ID; it is not a strong identity proof.
    allowed_admin_id = os.getenv("TELEGRAM_ADMIN_ID", "").strip()
    try:
        telegram_user_id = int(body.get("telegram_user_id", 0))
    except (TypeError, ValueError):
        telegram_user_id = 0
    if not allowed_admin_id.isdigit() or telegram_user_id != int(allowed_admin_id):
        raise HTTPException(status_code=403, detail="This Telegram account is not the PeroGram administrator")
    return {"ok": True, "access_token": make_admin_token(telegram_user_id), "token_type": "bearer", "expires_in": 28800}

@app.post("/admin/auth/request-code")
async def admin_request_code(db: Session = Depends(get_db)):
    api_id, api_hash, phone, admin_id = telegram_credentials()
    client = TelegramClient(StringSession(), api_id, api_hash)
    try:
        await client.connect()
        sent = await client.send_code_request(phone)
        row = db.get(AdminTelegramAuth, 1)
        if not row:
            row = AdminTelegramAuth(id=1, phone=phone, session_string=client.session.save(), phone_code_hash=sent.phone_code_hash, authorized=False)
            db.add(row)
        else:
            row.phone, row.session_string, row.phone_code_hash, row.authorized = phone, client.session.save(), sent.phone_code_hash, False
        db.commit()
        return {"ok": True, "message": "Telegram login code requested. Check the official Telegram service chat."}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Telegram could not send the login code: {type(exc).__name__}")
    finally:
        await client.disconnect()

async def finish_admin_telegram_login(code: str, password: Optional[str], db: Session):
    api_id, api_hash, phone, admin_id = telegram_credentials()
    row = get_admin_auth(db)
    if row.phone != phone or not row.phone_code_hash:
        raise HTTPException(status_code=400, detail="Login code request is missing or expired; request a new code")
    client = TelegramClient(StringSession(row.session_string), api_id, api_hash)
    try:
        await client.connect()
        try:
            if password is None:
                await client.sign_in(phone=phone, code=code, phone_code_hash=row.phone_code_hash)
            else:
                await client.sign_in(password=password)
        except SessionPasswordNeededError:
            row.session_string = client.session.save()
            db.commit()
            return {"ok": False, "password_required": True, "message": "Telegram two-step verification password is required"}
        me = await client.get_me()
        if not me or not getattr(me, "phone", None) or me.phone != phone.lstrip("+") or me.id != admin_id:
            raise HTTPException(status_code=403, detail="The authenticated Telegram account is not the configured PeroGram administrator")
        row.session_string, row.phone_code_hash, row.authorized = client.session.save(), None, True
        db.commit()
        return {"ok": True, "access_token": make_admin_token(me.id), "token_type": "bearer", "expires_in": 28800}
    except (PhoneCodeInvalidError, PhoneCodeExpiredError):
        raise HTTPException(status_code=400, detail="Telegram code is invalid or expired")
    except PasswordHashInvalidError:
        raise HTTPException(status_code=400, detail="Telegram two-step verification password is incorrect")
    finally:
        await client.disconnect()

@app.post("/admin/auth/verify-code")
async def admin_verify_code(body: dict, db: Session = Depends(get_db)):
    code = str(body.get("code", "")).strip().replace(" ", "")
    if not code or len(code) > 12:
        raise HTTPException(status_code=422, detail="A valid Telegram code is required")
    return await finish_admin_telegram_login(code, None, db)

@app.post("/admin/auth/verify-password")
async def admin_verify_password(body: dict, db: Session = Depends(get_db)):
    password = str(body.get("password", ""))
    if not password or len(password) > 256:
        raise HTTPException(status_code=422, detail="Telegram two-step verification password is required")
    return await finish_admin_telegram_login("", password, db)


@app.get("/users/verification")
def public_user_verification(phone: str = Query(min_length=8, max_length=20, pattern=r"^\+[1-9][0-9]{7,14}$"), db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.phone == phone, User.active == True))
    return {"verified": bool(user and user.verified)}


@app.get("/gifts")
def list_public_gifts(db: Session = Depends(get_db)):
    gifts = db.scalars(select(GiftCatalogItem).where(GiftCatalogItem.active == True, GiftCatalogItem.stock > 0).order_by(GiftCatalogItem.id.desc())).all()
    return {"gifts": [public_gift(g) for g in gifts]}

@app.get("/admin/wallet", dependencies=[Depends(require_admin)])
def get_admin_wallet(db: Session = Depends(get_db)):
    wallet = db.get(PeroGramAdminWallet, 1)
    if not wallet:
        wallet = PeroGramAdminWallet(id=1, stars_balance=0)
        db.add(wallet)
        db.commit()
        db.refresh(wallet)
    return {"stars_balance": wallet.stars_balance}

@app.post("/admin/wallet/credit", dependencies=[Depends(require_admin)])
def credit_admin_wallet(body: WalletCreditBody, db: Session = Depends(get_db)):
    wallet = db.get(PeroGramAdminWallet, 1)
    if not wallet:
        wallet = PeroGramAdminWallet(id=1, stars_balance=0)
        db.add(wallet)
    wallet.stars_balance += body.amount
    db.commit()
    return {"ok": True, "stars_balance": wallet.stars_balance}

@app.post("/gifts/send")
def send_user_gift(body: GiftSendBody, sender: User = Depends(current_user), db: Session = Depends(get_db)):
    username = body.username.strip().lstrip("@").lower()
    recipient = db.scalar(select(User).where(User.username == username, User.active == True))
    if not recipient:
        raise HTTPException(status_code=404, detail="PeroGram user not found")
    if recipient.id == sender.id:
        raise HTTPException(status_code=400, detail="You cannot send a gift to yourself")
    gift = db.scalar(select(GiftCatalogItem).where(GiftCatalogItem.gift_key == body.gift_key.strip().lower(), GiftCatalogItem.active == True))
    if not gift or gift.stock <= 0:
        raise HTTPException(status_code=404, detail="Gift not found or out of stock")
    if sender.stars_balance < gift.price_stars:
        raise HTTPException(status_code=400, detail="Not enough PeroGram Stars")
    sender.stars_balance -= gift.price_stars
    gift.stock -= 1
    received = ReceivedGift(recipient_id=recipient.id, sender_id=sender.id,
                            gift_name=gift.name, gift_key=gift.gift_key, price_stars=gift.price_stars)
    db.add(received)
    db.commit()
    db.refresh(received)
    return {"ok": True, "stars_balance": sender.stars_balance,
            "recipient": recipient.username, "gift": {"id": received.id, "name": received.gift_name, "gift_key": received.gift_key, "price_stars": received.price_stars}}

@app.get("/admin/gifts", dependencies=[Depends(require_admin)])
def list_admin_gifts(db: Session = Depends(get_db)):
    gifts = db.scalars(select(GiftCatalogItem).order_by(GiftCatalogItem.id.desc())).all()
    return {"gifts": [public_gift(g) for g in gifts]}

@app.post("/admin/gifts", dependencies=[Depends(require_admin)])
def create_gift(body: GiftCreateBody, db: Session = Depends(get_db)):
    key = body.gift_key.strip().lower()
    if db.scalar(select(GiftCatalogItem).where(GiftCatalogItem.gift_key == key)):
        raise HTTPException(status_code=409, detail="Gift with this key already exists")
    gift = GiftCatalogItem(name=body.name.strip(), gift_key=key, price_stars=body.price_stars, stock=body.stock, active=True)
    db.add(gift)
    db.commit()
    db.refresh(gift)
    return public_gift(gift)

@app.patch("/admin/gifts/{gift_id}", dependencies=[Depends(require_admin)])
def update_gift(gift_id: int, body: GiftUpdateBody, db: Session = Depends(get_db)):
    gift = db.get(GiftCatalogItem, gift_id)
    if not gift:
        raise HTTPException(status_code=404, detail="Gift not found")
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="No changes supplied")
    for key, value in changes.items():
        setattr(gift, key, value.strip() if key == "name" else value)
    db.commit()
    db.refresh(gift)
    return public_gift(gift)

@app.get("/admin/users", dependencies=[Depends(require_admin)])
def list_users(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)):
    users = db.scalars(select(User).order_by(User.id.desc()).limit(limit)).all()
    return {"users": [public_user(u) for u in users]}

@app.put("/admin/users/by-username/{username}/anonymous-number", dependencies=[Depends(require_admin)])
def set_anonymous_number(username: str, body: AnonymousNumberBody, db: Session = Depends(get_db)):
    normalized = username.strip().lstrip("@").lower()
    user = db.scalar(select(User).where(User.username == normalized))
    if not user:
        raise HTTPException(status_code=404, detail="PeroGram user not found")
    number = (body.number or "").strip()
    if not number:
        user.anonymous_number = None
    else:
        import re
        if not re.fullmatch(r"\+888[0-9]{8}", number):
            raise HTTPException(status_code=422, detail="Use +888 followed by 8 digits")
        existing = db.scalar(select(User).where(User.anonymous_number == number, User.id != user.id))
        if existing:
            raise HTTPException(status_code=409, detail="This anonymous number is already assigned")
        user.anonymous_number = number
    db.commit()
    db.refresh(user)
    return {"ok": True, "username": user.username, "anonymous_number": user.anonymous_number}


@app.put("/admin/users/by-username/{username}/verification", dependencies=[Depends(require_admin)])
def set_user_verification(username: str, body: VerificationBody, db: Session = Depends(get_db)):
    normalized = username.strip().lstrip("@").lower()
    user = db.scalar(select(User).where(User.username == normalized))
    if not user:
        raise HTTPException(status_code=404, detail="PeroGram user not found")
    admin_phone = os.getenv("TELEGRAM_ADMIN_PHONE", "").strip()
    if not admin_phone or not user.phone or user.phone != admin_phone:
        raise HTTPException(status_code=403, detail="Verification is reserved for the verified PeroGram owner account")
    user.verified = body.verified
    db.commit()
    db.refresh(user)
    return {"ok": True, "username": user.username, "verified": user.verified}


@app.patch("/admin/users/by-username/{username}", dependencies=[Depends(require_admin)])
def update_user_by_username(username: str, body: AdminUpdateBody, db: Session = Depends(get_db)):
    normalized = username.strip().lstrip("@").lower()
    user = db.scalar(select(User).where(User.username == normalized))
    if not user:
        raise HTTPException(status_code=404, detail="PeroGram user not found")
    return update_user(user.id, body, db)


@app.post("/admin/gifts/send", dependencies=[Depends(require_admin)])
def send_gift(body: GiftSendBody, db: Session = Depends(get_db)):
    username = body.username.strip().lstrip("@").lower()
    recipient = db.scalar(select(User).where(User.username == username, User.active == True))
    if not recipient:
        raise HTTPException(status_code=404, detail="PeroGram user not found")
    gift = db.scalar(select(GiftCatalogItem).where(
        GiftCatalogItem.gift_key == body.gift_key.strip().lower(),
        GiftCatalogItem.active == True
    ))
    if not gift:
        raise HTTPException(status_code=404, detail="Gift not found or inactive")
    if gift.stock <= 0:
        raise HTTPException(status_code=409, detail="Gift is out of stock")
    wallet = db.get(PeroGramAdminWallet, 1)
    if not wallet or wallet.stars_balance < gift.price_stars:
        raise HTTPException(status_code=400, detail="Not enough Stars in the admin wallet")
    wallet.stars_balance -= gift.price_stars
    gift.stock -= 1
    received = ReceivedGift(recipient_id=recipient.id, sender_id=None,
                            gift_name=gift.name, gift_key=gift.gift_key, price_stars=gift.price_stars)
    db.add(received)
    db.commit()
    db.refresh(received)
    return {"ok": True, "recipient": recipient.username,
            "wallet_stars_balance": wallet.stars_balance,
            "gift": {"id": received.id, "name": received.gift_name, "gift_key": received.gift_key, "price_stars": received.price_stars}}


@app.get("/admin/users/{user_id}", dependencies=[Depends(require_admin)])
def get_user(user_id: int, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return public_user(user)

@app.patch("/admin/users/{user_id}", dependencies=[Depends(require_admin)])
def update_user(user_id: int, body: AdminUpdateBody, db: Session = Depends(get_db)):
    if body.premium is None and body.gram_delta is None and body.stars_delta is None:
        raise HTTPException(status_code=400, detail="No changes supplied")
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    new_gram = user.gram_balance + (body.gram_delta or 0)
    new_stars = user.stars_balance + (body.stars_delta or 0)
    if new_gram < 0 or new_stars < 0:
        raise HTTPException(status_code=400, detail="Balances cannot be negative")
    if body.premium is not None:
        user.premium = body.premium
    user.gram_balance = new_gram
    user.stars_balance = new_stars
    db.commit()
    db.refresh(user)
    return public_user(user)

@app.post("/admin/users/bulk", dependencies=[Depends(require_admin)])
def bulk_update_users(body: AdminBulkBody, db: Session = Depends(get_db)):
    if not body.has_action():
        raise HTTPException(status_code=400, detail="No changes supplied")
    users = db.scalars(select(User).with_for_update()).all()
    if body.gram_delta is not None and any(u.gram_balance + body.gram_delta < 0 for u in users):
        raise HTTPException(status_code=400, detail="Gram deduction would make at least one balance negative")
    if body.stars_delta is not None and any(u.stars_balance + body.stars_delta < 0 for u in users):
        raise HTTPException(status_code=400, detail="Stars deduction would make at least one balance negative")
    for user in users:
        if body.premium is not None:
            user.premium = body.premium
        if body.gram_delta is not None:
            user.gram_balance += body.gram_delta
        if body.stars_delta is not None:
            user.stars_balance += body.stars_delta
    db.commit()
    return {"ok": True, "updated": len(users), "message": "Bulk update completed"}
