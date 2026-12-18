import os
import secrets
import hashlib
import hmac
from datetime import datetime, timezone
from typing import Optional

from fastapi import FastAPI, Depends, Header, HTTPException, Query
from fastapi.responses import HTMLResponse
from pathlib import Path
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, String, Integer, Boolean, DateTime, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker, Session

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
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

Base.metadata.create_all(bind=engine)
app = FastAPI(title="PeroGram API", version="1.0.0")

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
    active: Optional[bool] = None

def public_user(user: User):
    return {
        "id": user.id,
        "username": user.username,
        "premium": user.premium,
        "gram_balance": user.gram_balance,
        "active": user.active,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }

def require_admin(x_admin_key: str = Header(default="")):
    expected = os.getenv("ADMIN_API_KEY", "")
    if len(expected) < 32 or not hmac.compare_digest(x_admin_key, expected):
        raise HTTPException(status_code=401, detail="Invalid admin credentials")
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

@app.get("/me")
def me(user: User = Depends(current_user)):
    return public_user(user)

@app.get("/admin/users", dependencies=[Depends(require_admin)])
def search_users(username: str = Query(default="", max_length=32), limit: int = Query(default=50, ge=1, le=100), db: Session = Depends(get_db)):
    stmt = select(User).order_by(User.id.desc()).limit(limit)
    if username:
        stmt = select(User).where(User.username.contains(username.lower())).order_by(User.id.desc()).limit(limit)
    return {"users": [public_user(u) for u in db.scalars(stmt).all()]}

@app.get("/admin/users/{user_id}", dependencies=[Depends(require_admin)])
def get_user(user_id: int, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return public_user(user)

@app.patch("/admin/users/{user_id}", dependencies=[Depends(require_admin)])
def update_user(user_id: int, body: AdminUpdateBody, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if body.premium is not None:
        user.premium = body.premium
    if body.gram_delta is not None:
        new_balance = user.gram_balance + body.gram_delta
        if new_balance < 0:
            raise HTTPException(status_code=400, detail="Gram balance cannot be negative")
        user.gram_balance = new_balance
    if body.active is not None:
        user.active = body.active
    db.commit()
    db.refresh(user)
    return public_user(user)

@app.delete("/admin/users/{user_id}", dependencies=[Depends(require_admin)])
def disable_user(user_id: int, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.active = False
    db.commit()
    return {"ok": True, "message": "PeroGram account disabled", "user": public_user(user)}
