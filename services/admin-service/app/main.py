from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, Column, String, DateTime, JSON, func
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from pydantic import BaseModel
from pydantic_settings import BaseSettings
from datetime import datetime
from typing import Optional
import httpx, uuid, enum

class Settings(BaseSettings):
    SERVICE_NAME: str = "admin-service"
    DATABASE_URL: str = ""
    INTERNAL_TOKEN: str = "internal-service-secret-token"
    AUTH_SERVICE_URL: str = "http://auth-service:8001"
    USER_SERVICE_URL: str = "http://user-service:8002"
    TRANSACTION_SERVICE_URL: str = "http://transaction-service:8003"
    FRAUD_SERVICE_URL: str = "http://fraud-service:8004"
    NOTIFICATION_SERVICE_URL: str = "http://notification-service:8005"
    class Config: env_file = ".env"

settings = Settings()
engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True, pool_size=5)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class AuditLog(Base):
    __tablename__ = "audit_logs"
    id          = Column(String, primary_key=True)
    admin_id    = Column(String, nullable=False, index=True)
    action      = Column(String, nullable=False)
    resource    = Column(String, nullable=True)
    resource_id = Column(String, nullable=True)
    details     = Column(JSON, nullable=True)
    ip_address  = Column(String, nullable=True)
    created_at  = Column(DateTime, server_default=func.now())

Base.metadata.create_all(bind=engine, checkfirst=True)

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
    if not auth.startswith("Bearer "):
        raise HTTPException(401, "Not authenticated")
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.post(f"{settings.AUTH_SERVICE_URL}/internal/validate-token",
                         json={"token": auth.split(" ", 1)[1]},
                         headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
        if r.status_code != 200:
            raise HTTPException(401, "Invalid token")
        return r.json()

def require_admin(user: dict = Depends(get_current_user)):
    """IAM role check — admin role required for all admin endpoints."""
    if user.get("role") != "admin":
        raise HTTPException(403, "Admin access required")
    return user

async def svc_get(url: str, params: dict = None) -> dict:
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.get(url, params=params,
                        headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
        r.raise_for_status()
        return r.json()

async def svc_post(url: str, data: dict = None) -> dict:
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.post(url, json=data or {},
                         headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
        r.raise_for_status()
        return r.json()

async def svc_put(url: str, data: dict = None) -> dict:
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.put(url, json=data or {},
                        headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
        r.raise_for_status()
        return r.json()

def log_action(db: Session, admin_id: str, action: str, resource: str = None,
               resource_id: str = None, details: dict = None, ip: str = None):
    db.add(AuditLog(id=gen_uuid(), admin_id=admin_id, action=action,
                    resource=resource, resource_id=resource_id,
                    details=details or {}, ip_address=ip))
    db.commit()

# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(title="FinPay Admin Service", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

@app.get("/health")
def health(): return {"status": "ok", "service": settings.SERVICE_NAME}

# ── Dashboard — aggregates stats from all services ────────────────────────────
@app.get("/admin/dashboard")
async def dashboard(admin: dict = Depends(require_admin)):
    try:
        user_stats = await svc_get(f"{settings.USER_SERVICE_URL}/internal/stats")
    except: user_stats = {}
    try:
        txn_stats = await svc_get(f"{settings.TRANSACTION_SERVICE_URL}/internal/stats")
    except: txn_stats = {}
    try:
        fraud_stats = await svc_get(f"{settings.FRAUD_SERVICE_URL}/internal/stats")
    except: fraud_stats = {}

    return {
        "total_users":             user_stats.get("total_users", 0),
        "active_users":            user_stats.get("active_users", 0),
        "pending_kyc":             user_stats.get("pending_kyc", 0),
        "total_transactions_today": txn_stats.get("total_transactions_today", 0),
        "total_volume_today":       txn_stats.get("total_volume_today", 0.0),
        "total_balance":            txn_stats.get("total_balance", 0.0),
        "open_fraud_cases":         fraud_stats.get("open_cases", 0),
    }

# ── User Management ───────────────────────────────────────────────────────────
@app.get("/admin/users")
async def list_users(page: int = 1, per_page: int = 20, search: str = None,
                     admin: dict = Depends(require_admin)):
    return await svc_get(f"{settings.USER_SERVICE_URL}/internal/users",
                         params={"page": page, "per_page": per_page, "search": search or ""})

@app.post("/admin/users/{user_id}/action")
async def user_action(user_id: str, request: Request,
                      admin: dict = Depends(require_admin), db: Session = Depends(get_db)):
    body = await request.json()
    action = body.get("action")
    reason = body.get("reason", "")
    ip = request.headers.get("X-Forwarded-For", "")

    valid_actions = {"freeze", "unfreeze", "deactivate", "activate"}
    if action not in valid_actions:
        raise HTTPException(400, f"Invalid action. Must be one of: {valid_actions}")

    if action in ("freeze", "unfreeze"):
        endpoint = "lock-user" if action == "freeze" else "unlock-user"
        await svc_post(f"{settings.AUTH_SERVICE_URL}/internal/{endpoint}/{user_id}")

    if action in ("deactivate", "activate"):
        await svc_post(f"{settings.USER_SERVICE_URL}/internal/set-active/{user_id}",
                       {"is_active": action == "activate"})

    log_action(db, admin["user_id"], action, "user", user_id, {"reason": reason}, ip)
    return {"message": f"User {action}d successfully"}

# ── KYC Management ────────────────────────────────────────────────────────────
@app.get("/admin/kyc/queue")
async def kyc_queue(admin: dict = Depends(require_admin)):
    return await svc_get(f"{settings.USER_SERVICE_URL}/internal/kyc-queue")

@app.put("/admin/kyc/review/{doc_id}")
async def review_kyc(doc_id: str, request: Request,
                     admin: dict = Depends(require_admin), db: Session = Depends(get_db)):
    body = await request.json()
    ip = request.headers.get("X-Forwarded-For", "")

    await svc_put(f"{settings.USER_SERVICE_URL}/internal/kyc-review/{doc_id}", {
        **body,
        "reviewed_by": admin["user_id"]
    })

    # Notify user via notification service
    user_id = body.get("user_id", "")
    status  = body.get("status", "")
    if user_id and status in ("approved", "rejected"):
        event = "kyc_approved" if status == "approved" else "kyc_rejected"
        try:
            await svc_post(f"{settings.NOTIFICATION_SERVICE_URL}/internal/notify",
                           {"event": event, "payload": {
                               "user_id": user_id,
                               "rejection_reason": body.get("rejection_reason", "")
                           }})
        except: pass

    log_action(db, admin["user_id"], f"kyc_{status}", "kyc_document", doc_id,
               {"status": status, "reason": body.get("rejection_reason")}, ip)
    return {"message": f"KYC {status}"}

# ── Transaction Management ────────────────────────────────────────────────────
@app.get("/admin/transactions")
async def list_transactions(page: int = 1, per_page: int = 20,
                             flagged_only: bool = False, search: str = None,
                             admin: dict = Depends(require_admin)):
    return await svc_get(f"{settings.TRANSACTION_SERVICE_URL}/internal/all-transactions",
                         params={"page": page, "per_page": per_page,
                                 "flagged_only": flagged_only, "search": search or ""})

@app.post("/admin/transactions/{txn_id}/reverse")
async def reverse_transaction(txn_id: str, request: Request,
                               admin: dict = Depends(require_admin), db: Session = Depends(get_db)):
    body = await request.json()
    reason = body.get("reason", "")
    ip = request.headers.get("X-Forwarded-For", "")

    await svc_post(f"{settings.TRANSACTION_SERVICE_URL}/internal/reverse/{txn_id}",
                   {"reason": reason, "admin_id": admin["user_id"]})

    log_action(db, admin["user_id"], "reverse_transaction", "transaction", txn_id,
               {"reason": reason}, ip)
    return {"message": "Transaction reversed"}

# ── Fraud Case Management ─────────────────────────────────────────────────────
@app.get("/admin/fraud-cases")
async def list_fraud_cases(status: str = None, page: int = 1, per_page: int = 20,
                            admin: dict = Depends(require_admin)):
    return await svc_get(f"{settings.FRAUD_SERVICE_URL}/internal/cases",
                         params={"status": status or "", "page": page, "per_page": per_page})

@app.put("/admin/fraud-cases/{case_id}")
async def update_fraud_case(case_id: str, request: Request,
                             admin: dict = Depends(require_admin), db: Session = Depends(get_db)):
    body = await request.json()
    ip = request.headers.get("X-Forwarded-For", "")
    await svc_put(f"{settings.FRAUD_SERVICE_URL}/internal/cases/{case_id}",
                  {**body, "assigned_to": admin["user_id"]})
    log_action(db, admin["user_id"], "update_fraud_case", "fraud_case", case_id,
               {"status": body.get("status"), "notes": body.get("resolution_notes")}, ip)
    return {"message": "Fraud case updated"}

# ── Internal Audit Event Logging ─────────────────────────────────────────────
@app.post("/internal/log-auth-event")
async def log_auth_event(request: Request, db: Session = Depends(get_db)):
    """Receive authentication events from other services for audit logging"""
    require_internal(request)
    body = await request.json()
    
    # Create audit log entry for auth events
    audit_log = AuditLog(
        id=gen_uuid(),
        admin_id=body.get("user_id") or "system",
        action=body.get("event_type"),
        resource="authentication",
        resource_id=body.get("user_id"),
        details={
            **body.get("details", {}),
            "ip_address": body.get("ip_address"),
            "device_info": body.get("device_info"),
            "service": body.get("service"),
            "timestamp": body.get("timestamp")
        },
        ip_address=body.get("ip_address")
    )
    
    db.add(audit_log)
    db.commit()
    return {"message": "Auth event logged"}

@app.post("/internal/log-transaction-event")
async def log_transaction_event(request: Request, db: Session = Depends(get_db)):
    """Receive transaction events from transaction service for audit logging"""
    require_internal(request)
    body = await request.json()
    
    # Create audit log entry for transaction events
    audit_log = AuditLog(
        id=gen_uuid(),
        admin_id=body.get("user_id") or "system",
        action=body.get("event_type"),
        resource="transaction",
        resource_id=body.get("transaction_id"),
        details={
            **body.get("details", {}),
            "amount": body.get("amount"),
            "currency": body.get("currency", "USD"),
            "service": body.get("service"),
            "timestamp": body.get("timestamp")
        },
        ip_address=body.get("ip_address")
    )
    
    db.add(audit_log)
    db.commit()
    return {"message": "Transaction event logged"}

@app.post("/internal/log-user-data-event")
async def log_user_data_event(request: Request, db: Session = Depends(get_db)):
    """Receive user data change events from user service for audit logging"""
    require_internal(request)
    body = await request.json()
    
    # Create audit log entry for user data changes
    audit_log = AuditLog(
        id=gen_uuid(),
        admin_id=body.get("user_id") or "system",
        action=body.get("event_type"),
        resource="user_data",
        resource_id=body.get("user_id"),
        details={
            **body.get("details", {}),
            "service": body.get("service"),
            "timestamp": body.get("timestamp")
        },
        ip_address=body.get("ip_address")
    )
    
    db.add(audit_log)
    db.commit()
    return {"message": "User data event logged"}

# ── Audit Logs ────────────────────────────────────────────────────────────────
@app.get("/admin/audit-logs")
async def audit_logs(page: int = 1, per_page: int = 50,
                     admin: dict = Depends(require_admin), db: Session = Depends(get_db)):
    total = db.query(func.count(AuditLog.id)).scalar() or 0
    items = db.query(AuditLog).order_by(AuditLog.created_at.desc())\
              .offset((page-1)*per_page).limit(per_page).all()
    return {
        "total": total, "page": page,
        "items": [{"id": l.id, "admin_id": l.admin_id, "action": l.action,
                   "resource": l.resource, "resource_id": l.resource_id,
                   "details": l.details, "ip_address": l.ip_address,
                   "created_at": l.created_at} for l in items]
    }

# ── Budget Management (proxied from transaction service) ──────────────────────
@app.get("/admin/budgets/{user_id}")
async def user_budgets(user_id: str, admin: dict = Depends(require_admin)):
    # Budget data lives in transaction-service wallet context
    return {"message": "Budget data managed in transaction service"}
