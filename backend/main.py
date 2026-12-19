import os
import secrets
import hashlib
import hmac
import base64
import json
import time
from datetime import datetime, timezone
from typing import Optional

from fastapi import FastAPI, Depends, Header, HTTPException, Query
from fastapi.responses import HTMLResponse
from pathlib import Path
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, String, Integer, Boolean, DateTime, Text, select, inspect, text, UniqueConstraint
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
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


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


class AdminTelegramAuth(Base):
    __tablename__ = "admin_telegram_auth"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    phone: Mapped[str] = mapped_column(String(32))
    session_string: Mapped[str] = mapped_column(Text)
    phone_code_hash: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    authorized: Mapped[bool] = mapped_column(Boolean, default=False)


class Conversation(Base):
    __tablename__ = "perogram_conversations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)  # private, group, channel
    title: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    owner_id: Mapped[int] = mapped_column(Integer, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ConversationMember(Base):
    __tablename__ = "perogram_conversation_members"
    __table_args__ = (UniqueConstraint("conversation_id", "user_id", name="uq_perogram_chat_member"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    role: Mapped[str] = mapped_column(String(16), default="member")
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    last_read_message_id: Mapped[int] = mapped_column(Integer, default=0)


class ConversationMessage(Base):
    __tablename__ = "perogram_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(Integer, index=True)
    sender_id: Mapped[int] = mapped_column(Integer, index=True)
    body: Mapped[str] = mapped_column(Text)
    reply_to_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    edited_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


Base.metadata.create_all(bind=engine)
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

def password_digest(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1).hex()

class RegisterBody(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    password: str = Field(min_length=8, max_length=128)

class LoginBody(BaseModel):
    username: str
    password: str

class AdminUpdateBody(BaseModel):
    premium: Optional[bool] = None
    gram_delta: Optional[int] = Field(default=None, ge=-1000000, le=1000000)
    stars_delta: Optional[int] = Field(default=None, ge=-1000000, le=1000000)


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


class PrivateChatBody(BaseModel):
    username: str = Field(min_length=3, max_length=32)


class ChatCreateBody(BaseModel):
    kind: str = Field(pattern=r"^(group|channel)$")
    title: str = Field(min_length=1, max_length=128)
    member_usernames: list[str] = Field(default_factory=list, max_length=200)


class MessageCreateBody(BaseModel):
    text: str = Field(min_length=1, max_length=10000)
    reply_to_id: Optional[int] = Field(default=None, ge=1)


class MessageEditBody(BaseModel):
    text: str = Field(min_length=1, max_length=10000)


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
    salt = secrets.token_bytes(16)
    token = secrets.token_urlsafe(32)
    user = User(
        username=username,
        password_salt=salt.hex(),
        password_hash=password_digest(body.password, salt),
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        gram_balance=10,
        stars_balance=1000,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"user": public_user(user), "access_token": token, "token_type": "bearer"}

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


def chat_member(db: Session, conversation_id: int, user_id: int) -> Optional[ConversationMember]:
    return db.scalar(select(ConversationMember).where(
        ConversationMember.conversation_id == conversation_id,
        ConversationMember.user_id == user_id
    ))


def require_chat_member(db: Session, conversation_id: int, user_id: int) -> tuple[Conversation, ConversationMember]:
    conversation = db.get(Conversation, conversation_id)
    membership = chat_member(db, conversation_id, user_id)
    if not conversation or not membership:
        raise HTTPException(status_code=404, detail="PeroGram chat not found")
    return conversation, membership


def serialize_message(message: ConversationMessage, db: Session):
    sender = db.get(User, message.sender_id)
    return {
        "id": message.id,
        "chat_id": message.conversation_id,
        "sender_id": message.sender_id,
        "sender_username": sender.username if sender else "deleted",
        "text": "Сообщение удалено" if message.deleted else message.body,
        "reply_to_id": message.reply_to_id,
        "edited": message.edited_at is not None,
        "deleted": message.deleted,
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }


def serialize_chat(conversation: Conversation, db: Session, viewer_id: int):
    members = db.scalars(select(ConversationMember).where(
        ConversationMember.conversation_id == conversation.id
    )).all()
    last_message = db.scalar(select(ConversationMessage).where(
        ConversationMessage.conversation_id == conversation.id
    ).order_by(ConversationMessage.id.desc()).limit(1))
    title = conversation.title
    if conversation.kind == "private":
        other_id = next((m.user_id for m in members if m.user_id != viewer_id), None)
        other = db.get(User, other_id) if other_id else None
        title = other.username if other else "Личный чат"
    return {
        "id": conversation.id,
        "kind": conversation.kind,
        "title": title,
        "owner_id": conversation.owner_id,
        "member_count": len(members),
        "last_message": serialize_message(last_message, db) if last_message else None,
        "created_at": conversation.created_at.isoformat() if conversation.created_at else None,
    }


@app.get("/users/search")
def search_perogram_users(q: str = Query(min_length=1, max_length=32), user: User = Depends(current_user), db: Session = Depends(get_db)):
    query = q.strip().lstrip("@").lower()
    if not query:
        return {"users": []}
    users = db.scalars(select(User).where(
        User.active == True, User.id != user.id, User.username.contains(query)
    ).order_by(User.username).limit(30)).all()
    return {"users": [{"id": u.id, "username": u.username, "premium": u.premium} for u in users]}


@app.get("/chats")
def list_perogram_chats(user: User = Depends(current_user), db: Session = Depends(get_db)):
    memberships = db.scalars(select(ConversationMember).where(
        ConversationMember.user_id == user.id
    )).all()
    chats = [db.get(Conversation, m.conversation_id) for m in memberships]
    chats = [chat for chat in chats if chat is not None]
    chats.sort(key=lambda chat: (
        db.scalar(select(ConversationMessage.id).where(
            ConversationMessage.conversation_id == chat.id
        ).order_by(ConversationMessage.id.desc()).limit(1)) or 0
    ), reverse=True)
    return {"chats": [serialize_chat(chat, db, user.id) for chat in chats]}


@app.post("/chats/private")
def open_private_chat(body: PrivateChatBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    username = body.username.strip().lstrip("@").lower()
    other = db.scalar(select(User).where(User.username == username, User.active == True))
    if not other:
        raise HTTPException(status_code=404, detail="PeroGram user not found")
    if other.id == user.id:
        raise HTTPException(status_code=400, detail="Cannot create a private chat with yourself")
    my_chat_ids = select(ConversationMember.conversation_id).where(ConversationMember.user_id == user.id)
    their_chat_ids = select(ConversationMember.conversation_id).where(ConversationMember.user_id == other.id)
    existing = db.scalar(select(Conversation).where(
        Conversation.kind == "private",
        Conversation.id.in_(my_chat_ids),
        Conversation.id.in_(their_chat_ids)
    ).order_by(Conversation.id).limit(1))
    if existing:
        return serialize_chat(existing, db, user.id)
    conversation = Conversation(kind="private", owner_id=user.id)
    db.add(conversation)
    db.flush()
    db.add_all([
        ConversationMember(conversation_id=conversation.id, user_id=user.id, role="member"),
        ConversationMember(conversation_id=conversation.id, user_id=other.id, role="member")
    ])
    db.commit()
    db.refresh(conversation)
    return serialize_chat(conversation, db, user.id)


@app.post("/chats")
def create_perogram_chat(body: ChatCreateBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conversation = Conversation(kind=body.kind, title=body.title.strip(), owner_id=user.id)
    db.add(conversation)
    db.flush()
    db.add(ConversationMember(conversation_id=conversation.id, user_id=user.id, role="owner"))
    added = {user.id}
    for raw_username in body.member_usernames:
        username = raw_username.strip().lstrip("@").lower()
        member = db.scalar(select(User).where(User.username == username, User.active == True))
        if not member:
            raise HTTPException(status_code=404, detail=f"PeroGram user not found: {username}")
        if member.id not in added:
            db.add(ConversationMember(conversation_id=conversation.id, user_id=member.id, role="member"))
            added.add(member.id)
    db.commit()
    db.refresh(conversation)
    return serialize_chat(conversation, db, user.id)


@app.get("/chats/{chat_id}/messages")
def list_perogram_messages(chat_id: int, limit: int = Query(default=50, ge=1, le=100), before_id: Optional[int] = Query(default=None, ge=1), user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_chat_member(db, chat_id, user.id)
    query = select(ConversationMessage).where(ConversationMessage.conversation_id == chat_id)
    if before_id is not None:
        query = query.where(ConversationMessage.id < before_id)
    messages = db.scalars(query.order_by(ConversationMessage.id.desc()).limit(limit)).all()
    messages.reverse()
    return {"messages": [serialize_message(message, db) for message in messages]}


@app.post("/chats/{chat_id}/messages")
def send_perogram_message(chat_id: int, body: MessageCreateBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_chat_member(db, chat_id, user.id)
    text_value = body.text.strip()
    if not text_value:
        raise HTTPException(status_code=422, detail="Message cannot be empty")
    if body.reply_to_id is not None:
        reply = db.get(ConversationMessage, body.reply_to_id)
        if not reply or reply.conversation_id != chat_id or reply.deleted:
            raise HTTPException(status_code=404, detail="Reply target not found")
    message = ConversationMessage(conversation_id=chat_id, sender_id=user.id, body=text_value, reply_to_id=body.reply_to_id)
    db.add(message)
    db.commit()
    db.refresh(message)
    return serialize_message(message, db)


@app.patch("/chats/{chat_id}/messages/{message_id}")
def edit_perogram_message(chat_id: int, message_id: int, body: MessageEditBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_chat_member(db, chat_id, user.id)
    message = db.get(ConversationMessage, message_id)
    if not message or message.conversation_id != chat_id:
        raise HTTPException(status_code=404, detail="Message not found")
    if message.sender_id != user.id or message.deleted:
        raise HTTPException(status_code=403, detail="Only the author can edit this message")
    text_value = body.text.strip()
    if not text_value:
        raise HTTPException(status_code=422, detail="Message cannot be empty")
    message.body = text_value
    message.edited_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(message)
    return serialize_message(message, db)


@app.delete("/chats/{chat_id}/messages/{message_id}")
def delete_perogram_message(chat_id: int, message_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require_chat_member(db, chat_id, user.id)
    message = db.get(ConversationMessage, message_id)
    if not message or message.conversation_id != chat_id:
        raise HTTPException(status_code=404, detail="Message not found")
    if message.sender_id != user.id:
        raise HTTPException(status_code=403, detail="Only the author can delete this message")
    message.deleted = True
    message.body = ""
    db.commit()
    return {"ok": True, "message_id": message_id}


@app.post("/chats/{chat_id}/read/{message_id}")
def mark_perogram_chat_read(chat_id: int, message_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _, membership = require_chat_member(db, chat_id, user.id)
    message = db.get(ConversationMessage, message_id)
    if not message or message.conversation_id != chat_id:
        raise HTTPException(status_code=404, detail="Message not found")
    membership.last_read_message_id = max(membership.last_read_message_id, message_id)
    db.commit()
    return {"ok": True, "last_read_message_id": membership.last_read_message_id}


@app.post("/chats/{chat_id}/members")
def add_perogram_chat_members(chat_id: int, body: dict, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conversation, membership = require_chat_member(db, chat_id, user.id)
    if membership.role not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Only chat admins can add members")
    usernames = body.get("usernames", [])
    if not isinstance(usernames, list) or len(usernames) > 200:
        raise HTTPException(status_code=422, detail="A list of up to 200 usernames is required")
    added = []
    for raw in usernames:
        username = str(raw).strip().lstrip("@").lower()
        target = db.scalar(select(User).where(User.username == username, User.active == True))
        if not target:
            raise HTTPException(status_code=404, detail=f"PeroGram user not found: {username}")
        if not chat_member(db, chat_id, target.id):
            db.add(ConversationMember(conversation_id=chat_id, user_id=target.id, role="member"))
            added.append(username)
    db.commit()
    return {"ok": True, "added": added}


@app.delete("/chats/{chat_id}/members/me")
def leave_perogram_chat(chat_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conversation, membership = require_chat_member(db, chat_id, user.id)
    if membership.role == "owner":
        raise HTTPException(status_code=400, detail="Chat owner must transfer ownership before leaving")
    db.delete(membership)
    db.commit()
    return {"ok": True}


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
