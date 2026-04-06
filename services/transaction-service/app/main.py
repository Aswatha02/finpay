from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, Column, String, Float, Boolean, DateTime, Enum as SAEnum, func
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy import or_
from pydantic import BaseModel
from pydantic_settings import BaseSettings
from datetime import datetime, timedelta
from typing import Optional
from passlib.context import CryptContext
import httpx, uuid, secrets, string, enum

# Import budget router
from app.budget_router import router as budget_router

# ── Config ────────────────────────────────────────────────────────────────────
class Settings(BaseSettings):
    SERVICE_NAME: str = "transaction-service"
    DATABASE_URL: str = ""
    INTERNAL_TOKEN: str = "internal-service-secret-token"
    AUTH_SERVICE_URL: str = "http://auth-service:8001"
    USER_SERVICE_URL: str = "http://user-service:8002"
    ADMIN_SERVICE_URL: str = "http://admin-service:8006"
    FRAUD_SERVICE_URL: str = "http://fraud-service:8004"
    NOTIFICATION_SERVICE_URL: str = "http://notification-service:8005"
    DAILY_LIMIT_BASIC: float = 10000
    DAILY_LIMIT_FULL: float = 100000
    MIN_AMOUNT: float = 1
    MAX_SINGLE: float = 50000
    class Config: env_file = ".env"

settings = Settings()

# ── Database ──────────────────────────────────────────────────────────────────
engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True, pool_size=10)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

class TxnType(str, enum.Enum):
    DEPOSIT           = "deposit"
    WITHDRAWAL        = "withdrawal"
    TRANSFER_SENT     = "transfer_sent"
    TRANSFER_RECEIVED = "transfer_received"
    REFUND            = "refund"

class TxnStatus(str, enum.Enum):
    PENDING    = "pending"
    PROCESSING = "processing"
    COMPLETED  = "completed"
    FAILED     = "failed"
    REVERSED   = "reversed"
    HELD       = "held"

class Transaction(Base):
    __tablename__ = "transactions"
    id                   = Column(String, primary_key=True)
    reference_id         = Column(String, unique=True, nullable=False)
    user_id              = Column(String, nullable=False, index=True)
    counterparty_id      = Column(String, nullable=True)
    counterparty_username = Column(String, nullable=True)
    type                 = Column(SAEnum(TxnType, name="txntype", create_constraint=False, create_type=False), nullable=False)
    amount               = Column(Float, nullable=False)
    fee                  = Column(Float, default=0.0)
    net_amount           = Column(Float, nullable=False)
    balance_before       = Column(Float, nullable=False)
    balance_after        = Column(Float, nullable=False)
    status               = Column(SAEnum(TxnStatus, name="txnstatus", create_constraint=False, create_type=False), default=TxnStatus.PENDING)
    description          = Column(String, nullable=True)
    category             = Column(String, nullable=True)
    risk_score           = Column(Float, default=0.0)
    is_flagged           = Column(Boolean, default=False)
    flag_reason          = Column(String, nullable=True)
    ip_address           = Column(String, nullable=True)
    device_info          = Column(String, nullable=True)
    scheduled_at         = Column(DateTime, nullable=True)
    completed_at         = Column(DateTime, nullable=True)
    created_at           = Column(DateTime, server_default=func.now())

class Wallet(Base):
    __tablename__ = "wallets"
    user_id    = Column(String, primary_key=True)
    balance    = Column(Float, default=0.0)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

class ScheduledTransfer(Base):
    __tablename__ = "scheduled_transfers"
    id                 = Column(String, primary_key=True)
    user_id            = Column(String, nullable=False, index=True)
    recipient_username = Column(String, nullable=False)
    amount             = Column(Float, nullable=False)
    description        = Column(String, nullable=True)
    frequency          = Column(String, default="once")
    next_run_at        = Column(DateTime, nullable=False)
    last_run_at        = Column(DateTime, nullable=True)
    is_active          = Column(Boolean, default=True)
    created_at         = Column(DateTime, server_default=func.now())

# Create tables with checkfirst to avoid errors if they already exist
Base.metadata.create_all(bind=engine)

def get_db():
    db = SessionLocal()
    try: yield db
    finally: db.close()

# ── Helpers ───────────────────────────────────────────────────────────────────
def gen_uuid(): return str(uuid.uuid4())
def gen_ref(): return "TXN" + ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(12))

def fee_for(amount: float, txn_type: str) -> float:
    if txn_type == "transfer":
        if amount <= 1000: return 0.0
        elif amount <= 10000: return round(amount * 0.002, 2)
        else: return round(amount * 0.001, 2)
    elif txn_type == "withdrawal":
        return min(round(amount * 0.005, 2), 25.0)
    return 0.0

def get_or_create_wallet(db: Session, user_id: str) -> Wallet:
    w = db.query(Wallet).filter(Wallet.user_id == user_id).first()
    if not w:
        w = Wallet(user_id=user_id, balance=0.0)
        db.add(w); db.commit()
    return w

def require_internal(request: Request):
    if request.headers.get("X-Internal-Token") != settings.INTERNAL_TOKEN:
        raise HTTPException(403, "Internal access only")

async def get_current_user(request: Request) -> dict:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "): raise HTTPException(401, "Not authenticated")
    token = auth.split(" ", 1)[1]
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.post(f"{settings.AUTH_SERVICE_URL}/internal/validate-token",
                         json={"token": token},
                         headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
        if r.status_code != 200: raise HTTPException(401, "Invalid token")
        return r.json()

async def get_user_profile(user_id: str) -> dict:
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.get(f"{settings.USER_SERVICE_URL}/internal/users/{user_id}",
                        headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
        if r.status_code != 200: raise HTTPException(404, "User profile not found")
        return r.json()

async def get_user_by_username(username: str) -> dict:
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.get(f"{settings.USER_SERVICE_URL}/internal/users/by-username/{username}",
                        headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
        if r.status_code != 200: raise HTTPException(404, f"User '{username}' not found")
        return r.json()

async def check_fraud(user_id: str, amount: float, recipient_id: str = None,
                      ip: str = None, device: str = None) -> dict:
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.post(f"{settings.FRAUD_SERVICE_URL}/internal/score",
                             json={"user_id": user_id, "amount": amount,
                                   "recipient_id": recipient_id, "ip_address": ip, "device_info": device},
                             headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
            return r.json()
    except: return {"risk_score": 0, "reasons": []}

async def notify(event: str, payload: dict):
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            await c.post(f"{settings.NOTIFICATION_SERVICE_URL}/internal/notify",
                         json={"event": event, "payload": payload},
                         headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
    except Exception as e:
        print(f"[NOTIFY ERROR] {e}")
        pass

# Enhanced audit logging for transaction events
async def log_transaction_event(event_type: str, user_id: str, transaction_id: str, details: dict, ip: str):
    """Log transaction events to admin service for audit trail"""
    try:
        async with httpx.AsyncClient() as client:
            await client.post(f"{settings.ADMIN_SERVICE_URL}/internal/log-transaction-event", 
                json={
                    "event_type": event_type,
                    "user_id": user_id,
                    "transaction_id": transaction_id,
                    "ip_address": ip,
                    "details": details,
                    "service": "transaction-service",
                    "timestamp": datetime.utcnow().isoformat()
                },
                timeout=5.0
            )
    except Exception as e:
        # Log locally if admin service is unavailable
        print(f"[AUDIT] Failed to log transaction event: {e}")
        print(f"[AUDIT] Event: {event_type}, User: {user_id}, Transaction: {transaction_id}")

def check_daily_limit(db: Session, user_id: str, amount: float, kyc_tier: str) -> tuple:
    limit_map = {"full": settings.DAILY_LIMIT_FULL, "basic": settings.DAILY_LIMIT_BASIC, "none": settings.DAILY_LIMIT_BASIC}
    limit = limit_map.get(kyc_tier, settings.DAILY_LIMIT_BASIC)
    today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    spent = db.query(func.sum(Transaction.amount)).filter(
        Transaction.user_id == user_id,
        Transaction.created_at >= today,
        Transaction.status == TxnStatus.COMPLETED,
        Transaction.type.in_([TxnType.TRANSFER_SENT, TxnType.WITHDRAWAL])
    ).scalar() or 0
    if spent + amount > limit:
        return False, f"Daily limit ₹{limit:,.0f} exceeded. Remaining: ₹{max(0,limit-spent):,.0f}"
    return True, ""

# ── Schemas ───────────────────────────────────────────────────────────────────
class DepositReq(BaseModel):
    amount: float
    description: Optional[str] = None

class WithdrawReq(BaseModel):
    amount: float
    pin: str
    method: str = "bank_transfer"
    bank_account_id: str
    description: Optional[str] = None

class TransferReq(BaseModel):
    recipient_username: str
    amount: float
    pin: str
    description: Optional[str] = None
    category: Optional[str] = None

class ScheduleReq(BaseModel):
    recipient_username: str
    amount: float
    description: Optional[str] = None
    frequency: str = "once"
    next_run_at: datetime

# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(title="FinPay Transaction Service", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# Include budget router
app.include_router(budget_router)

@app.get("/health")
def health(): return {"status": "ok", "service": settings.SERVICE_NAME}

@app.post("/transactions/deposit")
async def deposit(req: DepositReq, request: Request,
                  user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    if req.amount < settings.MIN_AMOUNT:
        raise HTTPException(400, f"Min deposit ₹{settings.MIN_AMOUNT}")
    if req.amount > settings.MAX_SINGLE:
        raise HTTPException(400, f"Max single deposit ₹{settings.MAX_SINGLE:,}")

    wallet = get_or_create_wallet(db, user["user_id"])
    ref = gen_ref()
    bal_before = wallet.balance
    wallet.balance += req.amount

    txn = Transaction(
        id=gen_uuid(), reference_id=ref, user_id=user["user_id"],
        type=TxnType.DEPOSIT, amount=req.amount, fee=0.0, net_amount=req.amount,
        balance_before=bal_before, balance_after=wallet.balance,
        status=TxnStatus.COMPLETED, description=req.description or "Deposit",
        ip_address=request.headers.get("X-Forwarded-For"), completed_at=datetime.utcnow()
    )
    db.add(txn); db.commit()

    await notify("transaction", {"user_id": user["user_id"], "email": "",
                                  "type": "deposit", "amount": req.amount,
                                  "ref": ref, "balance": wallet.balance})
    
    # Enhanced audit logging for deposit events
    ip = request.headers.get("X-Forwarded-For", "")
    await log_transaction_event("deposit_completed", user["user_id"], ref, {
        "amount": req.amount,
        "description": req.description or "Deposit",
        "balance_before": bal_before,
        "balance_after": wallet.balance,
        "ip_address": ip
    }, ip)
    
    return {"reference_id": ref, "amount": req.amount, "balance": wallet.balance, "status": "completed"}

@app.post("/transactions/withdraw")
async def withdraw(req: WithdrawReq, request: Request,
                   user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    profile = await get_user_profile(user["user_id"])

    # Verify PIN via user service
    async with httpx.AsyncClient(timeout=5) as c:
        pr = await c.post(f"{settings.USER_SERVICE_URL}/users/me/verify-pin",
                          json={"pin": req.pin},
                          headers={"Authorization": request.headers.get("Authorization"),
                                   "X-Internal-Token": settings.INTERNAL_TOKEN})
        if pr.status_code != 200:
            raise HTTPException(400, "Invalid transaction PIN")

    if req.amount < settings.MIN_AMOUNT: raise HTTPException(400, f"Min withdrawal ₹{settings.MIN_AMOUNT}")
    ok, err = check_daily_limit(db, user["user_id"], req.amount, profile["kyc_tier"])
    if not ok: raise HTTPException(400, err)

    fee = fee_for(req.amount, "withdrawal")
    total = req.amount + fee
    wallet = get_or_create_wallet(db, user["user_id"])
    if wallet.balance < total:
        raise HTTPException(400, f"Insufficient balance. Available: ₹{wallet.balance:,.2f}")

    ip = request.headers.get("X-Forwarded-For", "")
    fraud = await check_fraud(user["user_id"], req.amount, ip=ip)
    risk_score = fraud.get("risk_score", 0)
    is_flagged = risk_score >= 70

    ref = gen_ref()
    bal_before = wallet.balance
    wallet.balance -= total

    status = TxnStatus.HELD if is_flagged else TxnStatus.COMPLETED
    txn = Transaction(
        id=gen_uuid(), reference_id=ref, user_id=user["user_id"],
        type=TxnType.WITHDRAWAL, amount=req.amount, fee=fee, net_amount=total,
        balance_before=bal_before, balance_after=wallet.balance if not is_flagged else bal_before,
        status=status, description=req.description or "Withdrawal",
        risk_score=risk_score, is_flagged=is_flagged,
        flag_reason=", ".join(fraud.get("reasons", [])) if is_flagged else None,
        ip_address=ip, completed_at=datetime.utcnow() if not is_flagged else None
    )
    db.add(txn)

    if is_flagged:
        wallet.balance = bal_before  # refund
    db.commit()

    if is_flagged:
        await notify("fraud_alert", {"user_id": user["user_id"], "email": profile["email"],
                                      "reason": txn.flag_reason, "amount": req.amount})
        raise HTTPException(403, f"Transaction held for fraud review. Ref: {ref}")

    await notify("transaction", {"user_id": user["user_id"], "email": profile["email"],
                                  "type": "withdrawal", "amount": req.amount, "ref": ref, "balance": wallet.balance})
    
    # Enhanced audit logging for withdrawal events
    await log_transaction_event("withdrawal_completed", user["user_id"], ref, {
        "amount": req.amount,
        "fee": fee,
        "description": req.description or "Withdrawal",
        "balance_before": bal_before,
        "balance_after": wallet.balance,
        "risk_score": risk_score,
        "is_flagged": is_flagged,
        "ip_address": ip
    }, ip)
    
    return {"reference_id": ref, "amount": req.amount, "fee": fee, "balance": wallet.balance, "status": "completed"}

@app.post("/transactions/transfer")
async def transfer(req: TransferReq, request: Request,
                   user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    profile = await get_user_profile(user["user_id"])

    async with httpx.AsyncClient(timeout=5) as c:
        pr = await c.post(f"{settings.USER_SERVICE_URL}/users/me/verify-pin",
                          json={"pin": req.pin},
                          headers={"Authorization": request.headers.get("Authorization")})
        if pr.status_code != 200: raise HTTPException(400, "Invalid transaction PIN")

    recipient = await get_user_by_username(req.recipient_username)
    if recipient["id"] == user["user_id"]: raise HTTPException(400, "Cannot transfer to yourself")

    if req.amount < settings.MIN_AMOUNT: raise HTTPException(400, f"Min transfer ₹{settings.MIN_AMOUNT}")
    if req.amount > settings.MAX_SINGLE: raise HTTPException(400, f"Max transfer ₹{settings.MAX_SINGLE:,}")
    ok, err = check_daily_limit(db, user["user_id"], req.amount, profile["kyc_tier"])
    if not ok: raise HTTPException(400, err)

    fee = fee_for(req.amount, "transfer")
    total = req.amount + fee
    sender_wallet = get_or_create_wallet(db, user["user_id"])
    if sender_wallet.balance < total:
        raise HTTPException(400, f"Insufficient balance. Available: ₹{sender_wallet.balance:,.2f}")

    ip = request.headers.get("X-Forwarded-For", "")
    fraud = await check_fraud(user["user_id"], req.amount, recipient_id=recipient["id"], ip=ip)
    risk_score = fraud.get("risk_score", 0)
    is_flagged = risk_score >= 70

    ref_sent = gen_ref()
    ref_recv = gen_ref()
    sb = sender_wallet.balance
    sender_wallet.balance -= total

    recv_wallet = get_or_create_wallet(db, recipient["id"])
    rb = recv_wallet.balance
    recv_wallet.balance += req.amount

    status = TxnStatus.HELD if is_flagged else TxnStatus.COMPLETED
    now = datetime.utcnow()

    sent = Transaction(
        id=gen_uuid(), reference_id=ref_sent,
        user_id=user["user_id"], counterparty_id=recipient["id"],
        counterparty_username=req.recipient_username,
        type=TxnType.TRANSFER_SENT, amount=req.amount, fee=fee, net_amount=total,
        balance_before=sb, balance_after=sender_wallet.balance if not is_flagged else sb,
        status=status, description=req.description, category=req.category,
        risk_score=risk_score, is_flagged=is_flagged,
        flag_reason=", ".join(fraud.get("reasons", [])) if is_flagged else None,
        ip_address=ip, completed_at=now if not is_flagged else None
    )
    recv = Transaction(
        id=gen_uuid(), reference_id=ref_recv,
        user_id=recipient["id"], counterparty_id=user["user_id"],
        counterparty_username=profile["username"],
        type=TxnType.TRANSFER_RECEIVED, amount=req.amount, fee=0.0, net_amount=req.amount,
        balance_before=rb, balance_after=recv_wallet.balance if not is_flagged else rb,
        status=status, ip_address=ip, completed_at=now if not is_flagged else None
    )
    db.add(sent); db.add(recv)

    if is_flagged:
        sender_wallet.balance = sb
        recv_wallet.balance = rb
    db.commit()

    if is_flagged:
        await notify("fraud_alert", {"user_id": user["user_id"], "email": profile["email"],
                                      "reason": sent.flag_reason, "amount": req.amount})
        raise HTTPException(403, f"Transaction held for fraud review. Ref: {ref_sent}")

    recv_profile = await get_user_profile(recipient["id"])
    await notify("transaction", {"user_id": user["user_id"], "email": profile["email"],
                                  "type": "transfer_sent", "amount": req.amount,
                                  "ref": ref_sent, "balance": sender_wallet.balance,
                                  "counterparty": req.recipient_username})
    await notify("transaction", {"user_id": recipient["id"], "email": recv_profile.get("email",""),
                                  "type": "transfer_received", "amount": req.amount,
                                  "ref": ref_recv, "balance": recv_wallet.balance,
                                  "counterparty": profile["username"]})
    
    # Enhanced audit logging for transaction events
    await log_transaction_event("transfer_completed", user["user_id"], ref_sent, {
        "amount": req.amount,
        "fee": fee,
        "recipient": req.recipient_username,
        "recipient_id": recipient["id"],
        "description": req.description,
        "category": req.category,
        "risk_score": risk_score,
        "is_flagged": is_flagged,
        "sender_balance_before": sb,
        "sender_balance_after": sender_wallet.balance,
        "recipient_balance_before": rb,
        "recipient_balance_after": recv_wallet.balance,
        "ip_address": ip
    }, ip)
    
    return {"message": "Transfer successful", "reference_id": ref_sent, "fee": fee}

@app.get("/transactions/history")
async def history(page: int = 1, per_page: int = 20, type: str = None,
                  status: str = None, search: str = None,
                  user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    q = db.query(Transaction).filter(Transaction.user_id == user["user_id"])
    if type:   q = q.filter(Transaction.type == type)
    if status: q = q.filter(Transaction.status == status)
    if search:
        q = q.filter(or_(Transaction.reference_id.ilike(f"%{search}%"),
                         Transaction.counterparty_username.ilike(f"%{search}%"),
                         Transaction.description.ilike(f"%{search}%")))
    total = q.count()
    items = q.order_by(Transaction.created_at.desc()).offset((page-1)*per_page).limit(per_page).all()
    return {"total": total, "page": page, "per_page": per_page,
            "pages": (total+per_page-1)//per_page,
            "items": [{"id": t.id, "reference_id": t.reference_id, "type": t.type,
                       "amount": t.amount, "fee": t.fee, "net_amount": t.net_amount,
                       "balance_before": t.balance_before, "balance_after": t.balance_after,
                       "status": t.status, "description": t.description, "category": t.category,
                       "counterparty_username": t.counterparty_username, "is_flagged": t.is_flagged,
                       "risk_score": t.risk_score, "created_at": t.created_at,
                       "completed_at": t.completed_at} for t in items]}

@app.get("/transactions/summary")
async def summary(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    wallet = get_or_create_wallet(db, user["user_id"])
    month_start = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0)
    def agg(types, since=None):
        q = db.query(func.sum(Transaction.amount)).filter(
            Transaction.user_id == user["user_id"],
            Transaction.type.in_(types),
            Transaction.status == TxnStatus.COMPLETED
        )
        if since: q = q.filter(Transaction.created_at >= since)
        return q.scalar() or 0.0
    return {
        "balance": wallet.balance,
        "month_income": agg(["deposit","transfer_received"], month_start),
        "month_spent":  agg(["withdrawal","transfer_sent"],  month_start),
        "total_transactions": db.query(func.count(Transaction.id)).filter(Transaction.user_id == user["user_id"]).scalar() or 0
    }

@app.post("/transactions/schedule")
async def schedule(req: ScheduleReq, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    recipient = await get_user_by_username(req.recipient_username)
    st = ScheduledTransfer(id=gen_uuid(), user_id=user["user_id"],
                           recipient_username=req.recipient_username, amount=req.amount,
                           description=req.description, frequency=req.frequency,
                           next_run_at=req.next_run_at)
    db.add(st); db.commit()
    return {"message": f"Transfer scheduled for {req.next_run_at}"}

@app.get("/transactions/schedule")
async def list_scheduled(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    return [{"id": s.id, "recipient_username": s.recipient_username, "amount": s.amount,
             "frequency": s.frequency, "next_run_at": s.next_run_at} for s in
            db.query(ScheduledTransfer).filter(ScheduledTransfer.user_id == user["user_id"],
                                               ScheduledTransfer.is_active == True).all()]

@app.delete("/transactions/schedule/{sid}")
async def cancel_scheduled(sid: str, user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    st = db.query(ScheduledTransfer).filter(ScheduledTransfer.id == sid,
                                             ScheduledTransfer.user_id == user["user_id"]).first()
    if not st: raise HTTPException(404, "Not found")
    st.is_active = False; db.commit()
    return {"message": "Cancelled"}

# ── Internal ──────────────────────────────────────────────────────────────────
@app.get("/internal/stats")
async def txn_stats(request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    today = datetime.utcnow().replace(hour=0, minute=0, second=0)
    return {
        "total_transactions_today": db.query(func.count(Transaction.id)).filter(Transaction.created_at >= today).scalar() or 0,
        "total_volume_today": db.query(func.sum(Transaction.amount)).filter(Transaction.created_at >= today, Transaction.status == "completed").scalar() or 0,
        "total_balance": db.query(func.sum(Wallet.balance)).scalar() or 0
    }

@app.get("/internal/all-transactions")
async def all_txns(request: Request, page: int = 1, per_page: int = 20,
                   flagged_only: bool = False, search: str = None, db: Session = Depends(get_db)):
    require_internal(request)
    q = db.query(Transaction)
    if flagged_only: q = q.filter(Transaction.is_flagged == True)
    if search: q = q.filter(or_(Transaction.reference_id.ilike(f"%{search}%"),
                                Transaction.counterparty_username.ilike(f"%{search}%")))
    total = q.count()
    items = q.order_by(Transaction.created_at.desc()).offset((page-1)*per_page).limit(per_page).all()
    return {"total": total, "page": page,
            "items": [{"id": t.id, "reference_id": t.reference_id, "user_id": t.user_id,
                       "type": t.type, "amount": t.amount, "status": t.status,
                       "is_flagged": t.is_flagged, "risk_score": t.risk_score,
                       "counterparty_username": t.counterparty_username,
                       "created_at": t.created_at} for t in items]}

@app.post("/internal/reverse/{txn_id}")
async def reverse_txn(txn_id: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    body = await request.json()
    txn = db.query(Transaction).filter(Transaction.id == txn_id).first()
    if not txn: raise HTTPException(404, "Not found")
    if txn.status != TxnStatus.COMPLETED: raise HTTPException(400, "Only completed transactions can be reversed")

    wallet = get_or_create_wallet(db, txn.user_id)
    if txn.type in [TxnType.TRANSFER_SENT, TxnType.WITHDRAWAL]:
        wallet.balance += txn.net_amount
    elif txn.type == TxnType.DEPOSIT:
        wallet.balance -= txn.amount
    txn.status = TxnStatus.REVERSED
    db.commit()
    return {"message": "Reversed"}

@app.post("/internal/record-fraud-txn")
async def record_fraud_txn(request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    body = await request.json()
    txn_id = body.get("transaction_id")
    if txn_id:
        txn = db.query(Transaction).filter(Transaction.id == txn_id).first()
        if txn:
            txn.is_flagged = True
            txn.flag_reason = body.get("reason", "")
            db.commit()
    return {"message": "ok"}
