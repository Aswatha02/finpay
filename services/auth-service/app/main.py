from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from pydantic import BaseModel, EmailStr, field_validator
from datetime import datetime, timedelta
from typing import Optional
import httpx, hashlib

from app.core.config import settings
from app.core.database import Base, engine, get_db, AuthUser, LoginHistory, RefreshToken, UserRole, SessionLocal

# Shared helpers (inlined to keep service self-contained)
from passlib.context import CryptContext
from jose import jwt, JWTError
import secrets, string, uuid

# ── Setup ────────────────────────────────────────────────────────────────────
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
Base.metadata.create_all(bind=engine)
app = FastAPI(title="FinPay Auth Service", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# ── Helpers ───────────────────────────────────────────────────────────────────
def gen_uuid(): return str(uuid.uuid4())
def hash_pw(pw): return pwd_context.hash(pw)
def verify_pw(plain, hashed): return pwd_context.verify(plain, hashed)
def gen_otp(): return ''.join(secrets.choice(string.digits) for _ in range(6))
def hash_token(t): return hashlib.sha256(t.encode()).hexdigest()

# ── Seed default admin on startup ─────────────────────────────────────────────
@app.on_event("startup")
def seed_admin():
    db = SessionLocal()
    try:
        if not db.query(AuthUser).filter(AuthUser.email == "admin@finpay.com").first():
            admin = AuthUser(
                id=gen_uuid(),
                email="admin@finpay.com",
                hashed_password=hash_pw("admin123"),
                role=UserRole.ADMIN,
                is_active=True
            )
            db.add(admin)
            db.commit()
            print("[AUTH] Default admin created: admin@finpay.com / admin123")
    except Exception as e:
        print(f"[AUTH] Admin seed error: {e}")
    finally:
        db.close()

def make_access_token(user_id: str, role: str) -> str:
    exp = datetime.utcnow() + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    return jwt.encode({"sub": user_id, "role": role, "type": "access", "exp": exp},
                      settings.SECRET_KEY, algorithm="HS256")

def make_refresh_token(user_id: str) -> str:
    exp = datetime.utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    return jwt.encode({"sub": user_id, "type": "refresh", "exp": exp},
                      settings.SECRET_KEY, algorithm="HS256")

def decode_token(token: str):
    try:
        return jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
    except JWTError:
        return None

def get_client_info(request: Request):
    ip = request.headers.get("X-Forwarded-For", getattr(request.client, "host", "unknown"))
    device = request.headers.get("User-Agent", "unknown")[:200]
    return ip, device

# Enhanced audit logging for authentication events
async def log_auth_event(event_type: str, user_id: str, ip: str, device: str, details: dict):
    """Log authentication events to admin service for audit trail"""
    try:
        async with httpx.AsyncClient() as client:
            await client.post(f"{settings.ADMIN_SERVICE_URL}/internal/log-auth-event", 
                json={
                    "event_type": event_type,
                    "user_id": user_id,
                    "ip_address": ip,
                    "device_info": device,
                    "details": details,
                    "service": "auth-service",
                    "timestamp": datetime.utcnow().isoformat()
                },
                timeout=5.0
            )
    except Exception as e:
        # Log locally if admin service is unavailable
        print(f"[AUDIT] Failed to log auth event: {e}")
        print(f"[AUDIT] Event: {event_type}, User: {user_id}, IP: {ip}")

def require_internal(request: Request):
    token = request.headers.get("X-Internal-Token", "")
    if token != settings.INTERNAL_TOKEN:
        raise HTTPException(403, "Internal access only")

async def notify(event: str, payload: dict):
    """Fire-and-forget notification to notification service."""
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            await c.post(f"{settings.NOTIFICATION_SERVICE_URL}/internal/notify",
                         json={"event": event, "payload": payload},
                         headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
    except Exception:
        pass  # Notification failure should never block auth

# ── Schemas ───────────────────────────────────────────────────────────────────
class RegisterRequest(BaseModel):
    id: str  # provided by user-service after creating profile
    email: EmailStr
    password: str
    role: str = "user"

    @field_validator("password")
    @classmethod
    def validate_pw(cls, v):
        if len(v) < 8: raise ValueError("Password must be at least 8 characters")
        return v

class LoginRequest(BaseModel):
    email: str
    password: str
    device_info: Optional[str] = None

class OTPVerifyRequest(BaseModel):
    email: str
    otp: str

class RefreshRequest(BaseModel):
    refresh_token: str

class TokenValidateRequest(BaseModel):
    token: str

# ── Routes ────────────────────────────────────────────────────────────────────

@app.get("/health")
def health(): return {"status": "ok", "service": settings.SERVICE_NAME}

@app.post("/auth/register")
async def register(req: RegisterRequest, db: Session = Depends(get_db)):
    if db.query(AuthUser).filter(AuthUser.email == req.email).first():
        raise HTTPException(400, "Email already registered")

    user = AuthUser(
        id=req.id,
        email=req.email,
        hashed_password=hash_pw(req.password),
        role=UserRole(req.role),
        is_active=True,
        otp_code=None,
        otp_expires_at=None
    )
    db.add(user)
    db.commit()

    return {"message": "Registered successfully"}

@app.post("/auth/verify-email")
async def verify_email(req: OTPVerifyRequest, db: Session = Depends(get_db)):
    user = db.query(AuthUser).filter(AuthUser.email == req.email).first()
    if not user: raise HTTPException(404, "User not found")
    if user.otp_code != req.otp: raise HTTPException(400, "Invalid OTP")
    if user.otp_expires_at < datetime.utcnow(): raise HTTPException(400, "OTP expired")
    user.is_active = True
    user.otp_code = None
    user.otp_expires_at = None
    db.commit()
    return {"message": "Email verified"}

@app.post("/auth/login")
async def login(req: LoginRequest, request: Request, db: Session = Depends(get_db)):
    ip, device = get_client_info(request)
    user = db.query(AuthUser).filter(AuthUser.email == req.email).first()

    def log(success, reason=None):
        if user:
            db.add(LoginHistory(id=gen_uuid(), user_id=user.id, ip_address=ip,
                                device_info=device, success=success, failure_reason=reason))
            db.commit()

    if not user or not verify_pw(req.password, user.hashed_password):
        if user:
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= settings.MAX_FAILED_LOGIN_ATTEMPTS:
                user.is_locked = True
                db.commit()
                await notify("account_locked", {"email": user.email})
            else:
                db.commit()
            log(False, "invalid_credentials")
            
            # Enhanced audit logging for failed login
            await log_auth_event("login_failed", user.id, ip, device, {
                "email": user.email,
                "reason": "invalid_credentials",
                "failed_attempts": user.failed_login_attempts,
                "account_locked": user.failed_login_attempts >= settings.MAX_FAILED_LOGIN_ATTEMPTS
            })
        else:
            # Log attempt with non-existent email
            await log_auth_event("login_failed", None, ip, device, {
                "email": req.email,
                "reason": "user_not_found"
            })
        raise HTTPException(401, "Invalid email or password")

    if user.is_locked:  
        await log_auth_event("login_blocked", user.id, ip, device, {
            "email": user.email,
            "reason": "account_locked"
        })
        raise HTTPException(403, "Account locked. Contact support.")
    if not user.is_active: 
        await log_auth_event("login_blocked", user.id, ip, device, {
            "email": user.email,
            "reason": "email_not_verified"
        })
        raise HTTPException(403, "Email not verified")

    # New device detection
    if user.last_login_device and user.last_login_device != device:
        await notify("new_device_login", {"email": user.email, "ip": ip, "device": device})
        await log_auth_event("new_device_login", user.id, ip, device, {
            "email": user.email,
            "new_device": device,
            "previous_device": user.last_login_device
        })

    user.failed_login_attempts = 0
    user.last_login_at = datetime.utcnow()
    user.last_login_ip = ip
    user.last_login_device = device
    db.commit()
    log(True)
    
    # Enhanced audit logging for successful login
    await log_auth_event("login_success", user.id, ip, device, {
        "email": user.email,
        "role": user.role.value,
        "login_method": "password"
    })

    # MFA flow
    if user.mfa_enabled:
        otp = gen_otp()
        user.otp_code = otp
        user.otp_expires_at = datetime.utcnow() + timedelta(minutes=5)
        db.commit()
        await notify("email_otp", {"email": user.email, "otp": otp, "purpose": "mfa_login"})
        return {"mfa_required": True, "message": "OTP sent to email"}

    # Issue tokens
    access = make_access_token(user.id, user.role)
    refresh = make_refresh_token(user.id)
    rt = RefreshToken(id=gen_uuid(), user_id=user.id, token_hash=hash_token(refresh),
                      expires_at=datetime.utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS))
    db.add(rt); db.commit()
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer", "mfa_required": False}

@app.post("/auth/verify-otp")
async def verify_otp(req: OTPVerifyRequest, db: Session = Depends(get_db)):
    user = db.query(AuthUser).filter(AuthUser.email == req.email).first()
    if not user: raise HTTPException(404, "User not found")
    if user.otp_code != req.otp: raise HTTPException(400, "Invalid OTP")
    if user.otp_expires_at < datetime.utcnow(): raise HTTPException(400, "OTP expired")
    user.otp_code = None; user.otp_expires_at = None; db.commit()

    access  = make_access_token(user.id, user.role)
    refresh = make_refresh_token(user.id)
    rt = RefreshToken(id=gen_uuid(), user_id=user.id, token_hash=hash_token(refresh),
                      expires_at=datetime.utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS))
    db.add(rt); db.commit()
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer"}

@app.post("/auth/refresh")
async def refresh_token(req: RefreshRequest, db: Session = Depends(get_db)):
    payload = decode_token(req.refresh_token)
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(401, "Invalid refresh token")
    user_id = payload.get("sub")
    stored = db.query(RefreshToken).filter(
        RefreshToken.user_id == user_id,
        RefreshToken.token_hash == hash_token(req.refresh_token),
        RefreshToken.is_revoked == False,
        RefreshToken.expires_at > datetime.utcnow()
    ).first()
    if not stored: raise HTTPException(401, "Refresh token expired or revoked")

    user = db.query(AuthUser).filter(AuthUser.id == user_id).first()
    if not user: raise HTTPException(401, "User not found")

    stored.is_revoked = True
    new_refresh = make_refresh_token(user.id)
    db.add(RefreshToken(id=gen_uuid(), user_id=user.id, token_hash=hash_token(new_refresh),
                        expires_at=datetime.utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)))
    db.commit()
    return {"access_token": make_access_token(user.id, user.role),
            "refresh_token": new_refresh, "token_type": "bearer"}

@app.post("/auth/logout")
async def logout(req: RefreshRequest, db: Session = Depends(get_db)):
    stored = db.query(RefreshToken).filter(
        RefreshToken.token_hash == hash_token(req.refresh_token)
    ).first()
    if stored: stored.is_revoked = True; db.commit()
    return {"message": "Logged out"}

# ── Internal endpoints (called by other services) ─────────────────────────────
@app.post("/internal/validate-token")
async def validate_token(req: TokenValidateRequest, request: Request):
    require_internal(request)
    payload = decode_token(req.token)
    if not payload or payload.get("type") != "access":
        raise HTTPException(401, "Invalid token")
    return {"user_id": payload.get("sub"), "role": payload.get("role")}

@app.post("/internal/enable-mfa/{user_id}")
async def enable_mfa(user_id: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    user = db.query(AuthUser).filter(AuthUser.id == user_id).first()
    if not user: raise HTTPException(404, "Not found")
    user.mfa_enabled = True; db.commit()
    return {"message": "MFA enabled"}

@app.post("/internal/disable-mfa/{user_id}")
async def disable_mfa(user_id: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    user = db.query(AuthUser).filter(AuthUser.id == user_id).first()
    if not user: raise HTTPException(404, "Not found")
    user.mfa_enabled = False; db.commit()
    return {"message": "MFA disabled"}

@app.get("/internal/login-history/{user_id}")
async def login_history(user_id: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    logs = db.query(LoginHistory).filter(LoginHistory.user_id == user_id)\
             .order_by(LoginHistory.created_at.desc()).limit(20).all()
    return [{"ip": l.ip_address, "device": l.device_info, "success": l.success, "at": l.created_at} for l in logs]

@app.post("/internal/set-role/{user_id}")
async def set_role(user_id: str, role: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    user = db.query(AuthUser).filter(AuthUser.id == user_id).first()
    if not user: raise HTTPException(404, "Not found")
    user.role = UserRole(role); db.commit()
    return {"message": f"Role set to {role}"}

@app.post("/internal/lock-user/{user_id}")
async def lock_user(user_id: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    user = db.query(AuthUser).filter(AuthUser.id == user_id).first()
    if not user: raise HTTPException(404, "Not found")
    user.is_locked = True; db.commit()
    return {"message": "User locked"}

@app.post("/internal/unlock-user/{user_id}")
async def unlock_user(user_id: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    user = db.query(AuthUser).filter(AuthUser.id == user_id).first()
    if not user: raise HTTPException(404, "Not found")
    user.is_locked = False; user.failed_login_attempts = 0; db.commit()
    return {"message": "User unlocked"}
