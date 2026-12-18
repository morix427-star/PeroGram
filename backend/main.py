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
from sqlalchemy import create_engine, String, Integer, Boolean, DateTime, select, inspect, text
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
    stars_balance: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

Base.metadata.create_all(bind=engine)
# Upgrade databases created by earlier versions without deleting existing balances.
if "stars_balance" not in {column["name"] for column in inspect(engine).get_columns("users")}:
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE users ADD COLUMN stars_balance INTEGER NOT NULL DEFAULT 0"))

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
def list_users(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)):
    users = db.scalars(select(User).order_by(User.id.desc()).limit(limit)).all()
    return {"users": [public_user(u) for u in users]}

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
