from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, Column, String, Boolean, DateTime, Enum as SAEnum, Text, JSON, func
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from pydantic import BaseModel
from pydantic_settings import BaseSettings
from datetime import datetime
from typing import Optional
import httpx
import uuid
import enum
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import logging

# Import enhanced notification system (temporarily disabled)
# from app.enhanced_notifications import (
#     router as enhanced_router, websocket_manager,
#     NotificationType, NotificationChannel, NotificationPriority
# )

logger = logging.getLogger(__name__)

class Settings(BaseSettings):
    SERVICE_NAME: str = "notification-service"
    DATABASE_URL: str = ""
    INTERNAL_TOKEN: str = "internal-service-secret-token"
    AUTH_SERVICE_URL: str = "http://auth-service:8001"
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    class Config: env_file = ".env"

settings = Settings()
engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True, pool_size=5)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class NotifType(str, enum.Enum):
    TRANSACTION = "transaction"
    KYC         = "kyc"
    SECURITY    = "security"
    FRAUD       = "fraud"
    BUDGET      = "budget"
    SYSTEM      = "system"

class Notification(Base):
    __tablename__ = "notifications"
    id         = Column(String, primary_key=True)
    user_id    = Column(String, nullable=False, index=True)
    type       = Column(SAEnum(NotifType), nullable=False)
    title      = Column(String, nullable=False)
    message    = Column(Text, nullable=False)
    is_read    = Column(Boolean, default=False)
    data       = Column(JSON, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

Base.metadata.create_all(bind=engine)

def get_db():
    db = SessionLocal()
    try: yield db
    finally: db.close()

def gen_uuid(): return str(uuid.uuid4())

def require_internal(request: Request):
    if request.headers.get("X-Internal-Token") != settings.INTERNAL_TOKEN:
        raise HTTPException(403, "Internal access only")

async def get_current_user(request: Request) -> dict:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "): raise HTTPException(401, "Not authenticated")
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.post(f"{settings.AUTH_SERVICE_URL}/internal/validate-token",
                         json={"token": auth.split(" ",1)[1]},
                         headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
        if r.status_code != 200: raise HTTPException(401, "Invalid token")
        return r.json()

def send_email(to: str, subject: str, html: str):
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
        logger.info(f"[EMAIL SKIP] To:{to} Subject:{subject}")
        return
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = f"FinPay <{settings.SMTP_USER}>"
        msg["To"] = to
        msg.attach(MIMEText(html, "html"))
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as s:
            s.starttls()
            s.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            s.sendmail(settings.SMTP_USER, to, msg.as_string())
    except Exception as e:
        logger.error(f"Email failed: {e}")

def create_notif(db: Session, user_id: str, type: NotifType, title: str, message: str, data: dict = None):
    n = Notification(id=gen_uuid(), user_id=user_id, type=type, title=title, message=message, data=data or {})
    db.add(n); db.commit()
    return n

# ── Event handlers ────────────────────────────────────────────────────────────
def handle_transaction(payload: dict, db: Session):
    uid = payload.get("user_id", "")
    email = payload.get("email", "")
    txn_type = payload.get("type", "")
    amount = payload.get("amount", 0)
    ref = payload.get("ref", "")
    balance = payload.get("balance", 0)
    counterparty = payload.get("counterparty", "")

    is_credit = txn_type in ["deposit", "transfer_received", "refund"]
    action = "Credited" if is_credit else "Debited"
    emoji = "💰" if is_credit else "💸"
    cp_str = f" · {counterparty}" if counterparty else ""

    create_notif(db, uid, NotifType.TRANSACTION,
                 f"{emoji} ₹{amount:,.2f} {action}",
                 f"Your account was {action.lower()} ₹{amount:,.2f}{cp_str}. Balance: ₹{balance:,.2f}. Ref: {ref}",
                 {"ref": ref, "amount": amount, "type": txn_type})

    if email:
        send_email(email, f"[FinPay] Transaction Alert: ₹{amount:,.2f} {action}",
            f"""<div style="font-family:Arial;max-width:600px;margin:0 auto;padding:20px">
            <h2 style="color:#1a1a2e">FinPay Transaction Alert</h2>
            <div style="background:#f8f9fa;border-radius:8px;padding:20px;margin:20px 0">
              <p style="font-size:24px;font-weight:bold;color:{'#28a745' if is_credit else '#dc3545'}">{emoji} ₹{amount:,.2f} {action}</p>
              <p>Balance: <strong>₹{balance:,.2f}</strong></p>
              <p>Ref: <code>{ref}</code></p>
            </div>
            <p style="color:#666;font-size:12px">Not you? Contact support immediately.</p></div>""")

def handle_email_otp(payload: dict, db: Session):
    email = payload.get("email", "")
    otp = payload.get("otp", "")
    purpose = payload.get("purpose", "verify_email")
    subject = "[FinPay] Verify your email" if purpose == "verify_email" else "[FinPay] Login OTP"
    send_email(email, subject,
        f"""<div style="font-family:Arial;max-width:600px;margin:0 auto;padding:20px">
        <h2>{"Welcome to FinPay!" if purpose=="verify_email" else "Login OTP"}</h2>
        <p>{"Your OTP to verify your email:" if purpose=="verify_email" else "Your login OTP:"}</p>
        <h1 style="letter-spacing:8px;color:#1a1a2e;text-align:center">{otp}</h1>
        <p>Expires in {"15" if purpose=="verify_email" else "5"} minutes.</p></div>""")

def handle_kyc(payload: dict, db: Session):
    uid = payload.get("user_id", "")
    status = payload.get("status", "")
    reason = payload.get("rejection_reason", "")
    email = payload.get("email", "")
    if status == "submitted":
        create_notif(db, uid, NotifType.KYC, "📄 KYC Submitted", "Your KYC documents are under review.")
    elif status == "approved":
        create_notif(db, uid, NotifType.KYC, "✅ KYC Approved", "Your KYC is approved. Full limits unlocked.")
        if email: send_email(email, "[FinPay] KYC Approved ✅",
            "<p>Your KYC has been approved. You now have access to full transaction limits.</p>")
    elif status == "rejected":
        msg = f"KYC rejected. Reason: {reason or 'Please resubmit with valid documents.'}"
        create_notif(db, uid, NotifType.KYC, "❌ KYC Rejected", msg)
        if email: send_email(email, "[FinPay] KYC Rejected", f"<p>{msg}</p>")

def handle_fraud_alert(payload: dict, db: Session):
    uid = payload.get("user_id", "")
    reason = payload.get("reason", "")
    email = payload.get("email", "")
    create_notif(db, uid, NotifType.FRAUD, "⚠️ Suspicious Activity Detected",
                 f"Unusual activity detected: {reason}. If not you, contact support immediately.")
    if email:
        send_email(email, "[FinPay] Security Alert: Suspicious Activity",
            f"""<div style="font-family:Arial;padding:20px">
            <h2 style="color:#dc3545">⚠️ Suspicious Activity</h2>
            <p>We detected unusual activity: <strong>{reason}</strong></p>
            <p>If this wasn't you, contact support immediately.</p></div>""")

def handle_new_device(payload: dict, db: Session):
    email = payload.get("email", "")
    ip = payload.get("ip", "")
    device = payload.get("device", "")
    if email:
        send_email(email, "[FinPay] New Login Detected",
            f"""<div style="font-family:Arial;padding:20px">
            <h2 style="color:#dc3545">🔐 New Login</h2>
            <p>Login from new device:<br>IP: {ip}<br>Device: {device}</p>
            <p>Not you? Change your password immediately.</p></div>""")

def handle_account_locked(payload: dict, db: Session):
    email = payload.get("email", "")
    if email:
        send_email(email, "[FinPay] Account Locked",
            "<div style='font-family:Arial;padding:20px'><h2>Account Locked</h2><p>Your account was locked due to too many failed login attempts. Contact support to unlock.</p></div>")

def handle_budget_alert(payload: dict, db: Session):
    uid = payload.get("user_id", "")
    category = payload.get("category", "")
    pct = payload.get("percent_used", 0)
    create_notif(db, uid, NotifType.BUDGET, f"📊 Budget Alert: {category}",
                 f"You've used {pct:.0f}% of your {category} budget.")

EVENT_HANDLERS = {
    "transaction":       handle_transaction,
    "email_otp":         handle_email_otp,
    "kyc_submitted":     lambda p, db: handle_kyc({**p, "status": "submitted"}, db),
    "kyc_approved":      lambda p, db: handle_kyc({**p, "status": "approved"}, db),
    "kyc_rejected":      lambda p, db: handle_kyc({**p, "status": "rejected"}, db),
    "fraud_alert":       handle_fraud_alert,
    "new_device_login":  handle_new_device,
    "account_locked":    handle_account_locked,
    "budget_alert":      handle_budget_alert,
    "fraud_case_created": lambda p, db: None,
}

# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(title="FinPay Notification Service", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# Include enhanced notification router (temporarily disabled)
# app.include_router(enhanced_router, prefix="/enhanced")

@app.get("/health")
def health(): return {"status": "ok", "service": settings.SERVICE_NAME}

class NotifyRequest(BaseModel):
    event: str
    payload: dict

@app.post("/internal/notify")
async def receive_notification(req: NotifyRequest, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    handler = EVENT_HANDLERS.get(req.event)
    if handler:
        try: handler(req.payload, db)
        except Exception as e: logger.error(f"Notification handler error [{req.event}]: {e}")
    return {"message": "processed"}

# ── User-facing notification endpoints ────────────────────────────────────────
@app.get("/notifications")
async def get_notifications(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    items = db.query(Notification).filter(Notification.user_id == user["user_id"])\
              .order_by(Notification.created_at.desc()).limit(50).all()
    return [{"id": n.id, "type": n.type, "title": n.title, "message": n.message,
             "is_read": n.is_read, "data": n.data, "created_at": n.created_at} for n in items]

@app.get("/notifications/unread-count")
async def unread_count(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    count = db.query(func.count(Notification.id)).filter(
        Notification.user_id == user["user_id"], Notification.is_read == False
    ).scalar() or 0
    return {"count": count}

@app.put("/notifications/{notif_id}/read")
async def mark_read(notif_id: str, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    n = db.query(Notification).filter(Notification.id == notif_id, Notification.user_id == user["user_id"]).first()
    if n: n.is_read = True; db.commit()
    return {"message": "Marked as read"}

@app.put("/notifications/read-all")
async def mark_all_read(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    db.query(Notification).filter(Notification.user_id == user["user_id"], Notification.is_read == False)\
      .update({"is_read": True})
    db.commit()
    return {"message": "All read"}
