from fastapi import FastAPI, Depends, HTTPException, Request, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, Column, String, Boolean, DateTime, Enum as SAEnum, LargeBinary
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from pydantic import BaseModel, EmailStr, field_validator
from pydantic_settings import BaseSettings
from datetime import datetime, timedelta
from typing import Optional
from passlib.context import CryptContext
import httpx, uuid, secrets, string, enum, os, aiofiles, secrets, string

from app.core.config import settings
from app.core.database import (Base, engine, get_db, UserProfile, BankAccount,
                                KYCDocument, Beneficiary, KYCStatus, KYCTier, KYCDocType)

Base.metadata.create_all(bind=engine, checkfirst=True)
os.makedirs(settings.KYC_UPLOAD_DIR, exist_ok=True)

app = FastAPI(title="FinPay User Service", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def gen_uuid(): return str(uuid.uuid4())
def gen_account(): return ''.join(secrets.choice(string.digits) for _ in range(12))
def gen_upi(username): return ''.join(c for c in username.lower() if c.isalnum())[:8] + ''.join(secrets.choice(string.digits) for _ in range(4)) + "@finpay"

def require_internal(request: Request):
    if request.headers.get("X-Internal-Token") != settings.INTERNAL_TOKEN:
        raise HTTPException(403, "Internal access only")

async def get_current_user(request: Request) -> dict:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(401, "Not authenticated")
    token = auth.split(" ", 1)[1]
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.post(f"{settings.AUTH_SERVICE_URL}/internal/validate-token",
                             json={"token": token},
                             headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
            if r.status_code != 200:
                raise HTTPException(401, "Invalid token")
            return r.json()
    except httpx.RequestError:
        raise HTTPException(503, "Auth service unavailable")

async def notify(event: str, payload: dict):
    """Fire-and-forget notification to notification service."""
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            await c.post(f"{settings.NOTIFICATION_SERVICE_URL}/internal/notify",
                         json={"event": event, "payload": payload},
                         headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
    except Exception as e:
        print(f"[NOTIFY ERROR] {e}")
        pass

async def log_user_data_change(event_type: str, user_id: str, details: dict, ip: str = None):
    """Log user data changes to admin service for audit trail"""
    try:
        async with httpx.AsyncClient() as client:
            await client.post(f"{settings.ADMIN_SERVICE_URL}/internal/log-user-data-event", 
                json={
                    "event_type": event_type,
                    "user_id": user_id,
                    "ip_address": ip,
                    "details": details,
                    "service": "user-service",
                    "timestamp": datetime.utcnow().isoformat()
                },
                timeout=5.0
            )
    except Exception as e:
        # Log locally if admin service is unavailable
        print(f"[AUDIT] Failed to log user data event: {e}")
        print(f"[AUDIT] Event: {event_type}, User: {user_id}")

async def save_file(file: UploadFile, subdir: str) -> str:
    ext = os.path.splitext(file.filename or "doc.jpg")[1] or ".jpg"
    fname = f"{gen_uuid()}{ext}"
    path = os.path.join(settings.KYC_UPLOAD_DIR, subdir, fname)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    async with aiofiles.open(path, "wb") as f:
        await f.write(await file.read())
    return path

# ── Schemas ───────────────────────────────────────────────────────────────────
class RegisterUserRequest(BaseModel):
    email: EmailStr
    phone: str
    username: str
    full_name: str
    password: str

    @field_validator("password")
    @classmethod
    def pw_len(cls, v):
        if len(v) < 8: raise ValueError("Min 8 chars")
        return v

class BankAccountCreate(BaseModel):
    account_holder_name: str
    account_number: str
    ifsc_code: str
    bank_name: str
    upi_id: Optional[str] = None

class BeneficiaryCreate(BaseModel):
    username: str
    nickname: Optional[str] = None

class SetPINRequest(BaseModel):
    pin: str

    @field_validator("pin")
    @classmethod
    def pin_digits(cls, v):
        if not v.isdigit() or len(v) != 6: raise ValueError("PIN must be 6 digits")
        return v

# ── Registration (orchestrates auth + user) ───────────────────────────────────
@app.post("/users/register")
async def register(req: RegisterUserRequest, db: Session = Depends(get_db)):
    print(f"Registration request: {req}")
    
    if db.query(UserProfile).filter(UserProfile.email == req.email).first():
        print(f"Email already exists: {req.email}")
        raise HTTPException(400, "Email already registered")
    if db.query(UserProfile).filter(UserProfile.username == req.username).first():
        print(f"Username already exists: {req.username}")
        raise HTTPException(400, "Username taken")
    if db.query(UserProfile).filter(UserProfile.phone == req.phone).first():
        print(f"Phone already exists: {req.phone}")
        raise HTTPException(400, "Phone already registered")

    user_id = gen_uuid()

    # Create profile in our DB first
    profile = UserProfile(
        id=user_id, email=req.email, phone=req.phone,
        username=req.username, full_name=req.full_name,
        account_number=gen_account(), upi_id=gen_upi(req.username)
    )
    db.add(profile); db.commit()

    # Register credentials in auth-service
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(f"{settings.AUTH_SERVICE_URL}/auth/register",
                             json={"id": user_id, "email": req.email, "password": req.password})
            print(f"Auth service response status: {r.status_code}")
            print(f"Auth service response text: {r.text}")
            
            if r.status_code != 200:
                db.delete(profile); db.commit()
                try:
                    detail = r.json().get("detail", "Auth registration failed")
                except Exception:
                    detail = r.text or "Auth registration failed"
                raise HTTPException(400, detail)
            
            # Return the OTP from auth service response
            auth_response = r.json()
            print(f"Returning auth response: {auth_response}")
            return auth_response
    except httpx.RequestError:
        db.delete(profile); db.commit()
        raise HTTPException(503, "Auth service unavailable")

@app.get("/health")
def health(): return {"status": "ok", "service": settings.SERVICE_NAME}

# ── Profile ───────────────────────────────────────────────────────────────────
@app.get("/users/me")
async def get_profile(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.query(UserProfile).filter(UserProfile.id == user["user_id"]).first()
    if not p: raise HTTPException(404, "Profile not found")
    return {
        "id": p.id, "email": p.email, "phone": p.phone,
        "username": p.username, "full_name": p.full_name,
        "account_number": p.account_number, "upi_id": p.upi_id,
        "kyc_status": p.kyc_status, "kyc_tier": p.kyc_tier,
        "role": user["role"], "is_active": p.is_active, "created_at": p.created_at
    }

@app.get("/users/search")
async def search_user(username: str, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.query(UserProfile).filter(UserProfile.username == username, UserProfile.is_active == True).first()
    if not p: raise HTTPException(404, "User not found")
    return {"id": p.id, "username": p.username, "full_name": p.full_name, "upi_id": p.upi_id}

@app.put("/users/me/pin")
async def set_pin(req: SetPINRequest, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.query(UserProfile).filter(UserProfile.id == user["user_id"]).first()
    if not p: raise HTTPException(404, "Not found")
    
    # Get old PIN status for audit
    old_pin_set = bool(p.transaction_pin_hash)
    
    p.transaction_pin_hash = pwd_context.hash(req.pin)
    db.commit()
    
    # Log PIN change for audit
    ip = None  # We'll need to get this from request headers
    await log_user_data_change("pin_set", user["user_id"], {
        "previous_pin_set": old_pin_set,
        "new_pin_set": True,
        "action": "transaction_pin_creation"
    }, ip)
    
    return {"message": "PIN set"}

@app.post("/users/me/verify-pin")
async def verify_pin(req: SetPINRequest, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.query(UserProfile).filter(UserProfile.id == user["user_id"]).first()
    if not p or not p.transaction_pin_hash:
        raise HTTPException(400, "PIN not set")
    if not pwd_context.verify(req.pin, p.transaction_pin_hash):
        raise HTTPException(400, "Invalid PIN")
    return {"valid": True}

# ── MFA proxy ─────────────────────────────────────────────────────────────────
@app.post("/users/me/enable-mfa")
async def enable_mfa(user: dict = Depends(get_current_user)):
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.post(f"{settings.AUTH_SERVICE_URL}/internal/enable-mfa/{user['user_id']}",
                         headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
    return r.json()

@app.post("/users/me/disable-mfa")
async def disable_mfa(user: dict = Depends(get_current_user)):
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.post(f"{settings.AUTH_SERVICE_URL}/internal/disable-mfa/{user['user_id']}",
                         headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
    return r.json()

@app.get("/users/me/login-history")
async def login_history(user: dict = Depends(get_current_user)):
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.get(f"{settings.AUTH_SERVICE_URL}/internal/login-history/{user['user_id']}",
                        headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
    return r.json()

# ── KYC ───────────────────────────────────────────────────────────────────────
@app.post("/kyc/submit")
async def submit_kyc(
    doc_type: str = Form(...),
    doc_number: str = Form(None),
    expires_at: str = Form(None),
    document: UploadFile = File(...),
    selfie: UploadFile = File(None),
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    try: doc_type_enum = KYCDocType(doc_type)
    except: raise HTTPException(400, f"Invalid doc type: {doc_type}")

    existing = db.query(KYCDocument).filter(
        KYCDocument.user_id == user["user_id"],
        KYCDocument.status.in_([KYCStatus.APPROVED])
    ).first()
    if existing: raise HTTPException(400, "KYC already approved")

    doc_path = await save_file(document, f"docs/{user['user_id']}")
    selfie_path = await save_file(selfie, f"selfies/{user['user_id']}") if selfie else None
    expires = datetime.fromisoformat(expires_at) if expires_at else None

    kyc = KYCDocument(
        id=gen_uuid(), user_id=user["user_id"], doc_type=doc_type_enum,
        doc_number=doc_number, file_path=doc_path, selfie_path=selfie_path,
        status=KYCStatus.PENDING, expires_at=expires
    )
    db.add(kyc)

    profile = db.query(UserProfile).filter(UserProfile.id == user["user_id"]).first()
    if profile: profile.kyc_status = KYCStatus.PENDING
    db.commit()

    await notify("kyc_submitted", {"user_id": user["user_id"]})
    return {"message": "KYC submitted for review"}

@app.get("/kyc/status")
async def kyc_status(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.query(UserProfile).filter(UserProfile.id == user["user_id"]).first()
    docs = db.query(KYCDocument).filter(KYCDocument.user_id == user["user_id"])\
             .order_by(KYCDocument.created_at.desc()).all()
    return {
        "kyc_status": p.kyc_status if p else "not_submitted",
        "kyc_tier": p.kyc_tier if p else "none",
        "documents": [{"id": d.id, "doc_type": d.doc_type, "status": d.status,
                        "rejection_reason": d.rejection_reason, "created_at": d.created_at} for d in docs]
    }

# ── Bank Accounts ─────────────────────────────────────────────────────────────
@app.post("/bank-accounts")
async def add_bank(req: BankAccountCreate, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    count = db.query(BankAccount).filter(BankAccount.user_id == user["user_id"]).count()
    acc = BankAccount(id=gen_uuid(), user_id=user["user_id"],
                      is_primary=(count == 0), **req.model_dump())
    db.add(acc); db.commit(); db.refresh(acc)
    return {"id": acc.id, "bank_name": acc.bank_name, "account_number": acc.account_number,
            "ifsc_code": acc.ifsc_code, "is_primary": acc.is_primary}

@app.get("/bank-accounts")
async def list_banks(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    return [{"id": a.id, "bank_name": a.bank_name, "account_number": a.account_number,
             "ifsc_code": a.ifsc_code, "account_holder_name": a.account_holder_name,
             "upi_id": a.upi_id, "is_primary": a.is_primary} for a in
            db.query(BankAccount).filter(BankAccount.user_id == user["user_id"]).all()]

@app.delete("/bank-accounts/{acc_id}")
async def delete_bank(acc_id: str, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    acc = db.query(BankAccount).filter(BankAccount.id == acc_id, BankAccount.user_id == user["user_id"]).first()
    if not acc: raise HTTPException(404, "Not found")
    db.delete(acc); db.commit()
    return {"message": "Removed"}

# ── Beneficiaries ─────────────────────────────────────────────────────────────
@app.post("/beneficiaries")
async def add_beneficiary(req: BeneficiaryCreate, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    recipient = db.query(UserProfile).filter(UserProfile.username == req.username).first()
    if not recipient: raise HTTPException(404, "User not found")
    if recipient.id == user["user_id"]: raise HTTPException(400, "Cannot add yourself")
    existing = db.query(Beneficiary).filter(Beneficiary.user_id == user["user_id"],
                                             Beneficiary.username == req.username).first()
    if existing: raise HTTPException(400, "Already a beneficiary")
    b = Beneficiary(id=gen_uuid(), user_id=user["user_id"],
                    beneficiary_user_id=recipient.id, username=req.username, nickname=req.nickname)
    db.add(b); db.commit()
    return {"id": b.id, "username": b.username, "nickname": b.nickname, "created_at": b.created_at}

@app.get("/beneficiaries")
async def list_beneficiaries(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    return [{"id": b.id, "username": b.username, "nickname": b.nickname}
            for b in db.query(Beneficiary).filter(Beneficiary.user_id == user["user_id"]).all()]

@app.delete("/beneficiaries/{ben_id}")
async def remove_beneficiary(ben_id: str, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    b = db.query(Beneficiary).filter(Beneficiary.id == ben_id, Beneficiary.user_id == user["user_id"]).first()
    if not b: raise HTTPException(404, "Not found")
    db.delete(b); db.commit()
    return {"message": "Removed"}

# ── Internal endpoints (for other services) ───────────────────────────────────
@app.get("/internal/users/{user_id}")
async def get_user_internal(user_id: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    p = db.query(UserProfile).filter(UserProfile.id == user_id).first()
    if not p: raise HTTPException(404, "Not found")
    return {"id": p.id, "username": p.username, "email": p.email, "phone": p.phone,
            "full_name": p.full_name, "kyc_tier": p.kyc_tier, "kyc_status": p.kyc_status,
            "transaction_pin_hash": p.transaction_pin_hash, "is_active": p.is_active}

@app.get("/internal/users/by-username/{username}")
async def get_user_by_username(username: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    p = db.query(UserProfile).filter(UserProfile.username == username).first()
    if not p: raise HTTPException(404, "Not found")
    return {"id": p.id, "username": p.username, "email": p.email,
            "full_name": p.full_name, "kyc_tier": p.kyc_tier}

@app.post("/internal/update-kyc/{user_id}")
async def update_kyc_internal(user_id: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    body = await request.json()
    p = db.query(UserProfile).filter(UserProfile.id == user_id).first()
    if not p: raise HTTPException(404, "Not found")
    p.kyc_status = body.get("status", p.kyc_status)
    if body.get("tier"): p.kyc_tier = body["tier"]
    db.commit()
    return {"message": "KYC updated"}

@app.get("/internal/kyc-queue")
async def kyc_queue(request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    docs = db.query(KYCDocument).filter(
        KYCDocument.status.in_(["pending", "under_review"])
    ).order_by(KYCDocument.created_at).all()
    result = []
    for d in docs:
        p = db.query(UserProfile).filter(UserProfile.id == d.user_id).first()
        result.append({"id": d.id, "user_id": d.user_id,
                       "username": p.username if p else "?",
                       "full_name": p.full_name if p else "?",
                       "doc_type": d.doc_type, "doc_number": d.doc_number,
                       "file_path": d.file_path.replace(settings.KYC_UPLOAD_DIR + '/', '') if d.file_path else None,
                       "selfie_path": d.selfie_path.replace(settings.KYC_UPLOAD_DIR + '/', '') if d.selfie_path else None,
                       "status": d.status, "created_at": d.created_at})
    return result

@app.put("/internal/kyc-review/{doc_id}")
async def kyc_review(doc_id: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    body = await request.json()
    doc = db.query(KYCDocument).filter(KYCDocument.id == doc_id).first()
    if not doc: raise HTTPException(404, "Not found")
    doc.status = body["status"]
    doc.rejection_reason = body.get("rejection_reason")
    doc.admin_notes = body.get("admin_notes")
    doc.reviewed_by = body.get("reviewed_by")
    doc.reviewed_at = datetime.utcnow()

    p = db.query(UserProfile).filter(UserProfile.id == doc.user_id).first()
    if p:
        p.kyc_status = body["status"]
        if body["status"] == "approved" and body.get("kyc_tier"):
            p.kyc_tier = body["kyc_tier"]
    db.commit()
    return {"message": "KYC reviewed"}

@app.get("/internal/stats")
async def user_stats(request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    from sqlalchemy import func
    total = db.query(func.count(UserProfile.id)).scalar() or 0
    active = db.query(func.count(UserProfile.id)).filter(UserProfile.is_active == True).scalar() or 0
    pending_kyc = db.query(func.count(KYCDocument.id)).filter(KYCDocument.status == "pending").scalar() or 0
    return {"total_users": total, "active_users": active, "pending_kyc": pending_kyc}

@app.post("/internal/set-active/{user_id}")
async def set_active(user_id: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    body = await request.json()
    p = db.query(UserProfile).filter(UserProfile.id == user_id).first()
    if not p: raise HTTPException(404, "Not found")
    p.is_active = body.get("is_active", True)
    db.commit()
    return {"message": "Updated"}

@app.get("/internal/users")
async def list_users_internal(request: Request, page: int = 1, per_page: int = 20,
                               search: str = None, db: Session = Depends(get_db)):
    require_internal(request)
    from sqlalchemy import or_
    q = db.query(UserProfile)
    if search:
        q = q.filter(or_(UserProfile.username.ilike(f"%{search}%"),
                         UserProfile.email.ilike(f"%{search}%"),
                         UserProfile.full_name.ilike(f"%{search}%")))
    total = q.count()
    users = q.offset((page-1)*per_page).limit(per_page).all()
    return {
        "total": total, "page": page, "per_page": per_page,
        "items": [{"id": u.id, "username": u.username, "email": u.email,
                   "full_name": u.full_name, "kyc_status": u.kyc_status,
                   "kyc_tier": u.kyc_tier, "is_active": u.is_active,
                   "created_at": u.created_at} for u in users]
    }

# ── File Serving for KYC Documents ─────────────────────────────────────────────
@app.get("/kyc/files/{file_path:path}")
async def serve_kyc_file(file_path: str, user: dict = Depends(get_current_user)):
    """Serve KYC files (documents and selfies) for admin review"""
    if user.get("role") != "admin":
        raise HTTPException(403, "Admin access required")
    
    full_path = os.path.join(settings.KYC_UPLOAD_DIR, file_path)
    if not os.path.exists(full_path):
        raise HTTPException(404, "File not found")
    
    # Validate the path is within the upload directory
    try:
        os.path.relpath(full_path, settings.KYC_UPLOAD_DIR)
    except ValueError:
        raise HTTPException(400, "Invalid file path")
    
    from fastapi.responses import FileResponse
    return FileResponse(full_path)
