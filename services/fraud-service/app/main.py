from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, Column, String, Float, Boolean, DateTime, Enum as SAEnum, Text, JSON, func
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from pydantic import BaseModel
from pydantic_settings import BaseSettings
from datetime import datetime, timedelta
from typing import Optional
import httpx, uuid, enum

class Settings(BaseSettings):
    SERVICE_NAME: str = "fraud-service"
    DATABASE_URL: str = ""
    INTERNAL_TOKEN: str = "internal-service-secret-token"
    NOTIFICATION_SERVICE_URL: str = "http://notification-service:8005"
    TRANSACTION_SERVICE_URL: str = "http://transaction-service:8003"
    MAX_TXN_PER_HOUR: int = 10
    FRAUD_AMOUNT_THRESHOLD: float = 25000
    HIGH_RISK_THRESHOLD: float = 70.0
    class Config: env_file = ".env"

settings = Settings()
engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True, pool_size=5)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class FraudStatus(str, enum.Enum):
    OPEN           = "open"
    REVIEWING      = "reviewing"
    RESOLVED       = "resolved"
    FALSE_POSITIVE = "false_positive"

class FraudCase(Base):
    __tablename__ = "fraud_cases"
    id               = Column(String, primary_key=True)
    user_id          = Column(String, nullable=False, index=True)
    transaction_id   = Column(String, nullable=True)
    reason           = Column(String, nullable=False)
    risk_score       = Column(Float, default=0.0)
    details          = Column(JSON, nullable=True)
    status           = Column(SAEnum(FraudStatus), default=FraudStatus.OPEN)
    assigned_to      = Column(String, nullable=True)
    resolution_notes = Column(Text, nullable=True)
    resolved_at      = Column(DateTime, nullable=True)
    created_at       = Column(DateTime, server_default=func.now())

class RiskEvent(Base):
    __tablename__ = "risk_events"
    id         = Column(String, primary_key=True)
    user_id    = Column(String, nullable=False, index=True)
    event_type = Column(String, nullable=False)
    risk_score = Column(Float, default=0.0)
    details    = Column(JSON, nullable=True)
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
    from jose import jwt, JWTError
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "): raise HTTPException(401, "Not authenticated")
    # Fraud service validates through auth service
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.post("http://auth-service:8001/internal/validate-token",
                         json={"token": auth.split(" ",1)[1]},
                         headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
        if r.status_code != 200: raise HTTPException(401, "Invalid token")
        return r.json()

async def notify(event: str, payload: dict):
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            await c.post(f"{settings.NOTIFICATION_SERVICE_URL}/internal/notify",
                         json={"event": event, "payload": payload},
                         headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
    except: pass

app = FastAPI(title="FinPay Fraud Service", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

@app.get("/health")
def health(): return {"status": "ok", "service": settings.SERVICE_NAME}

# ── Internal: score a transaction ─────────────────────────────────────────────
class ScoreRequest(BaseModel):
    user_id: str
    amount: float
    recipient_id: Optional[str] = None
    ip_address: Optional[str] = None
    device_info: Optional[str] = None

@app.post("/internal/score")
async def score_transaction(req: ScoreRequest, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    score = 0.0
    reasons = []

    # 1. High amount
    if req.amount >= settings.FRAUD_AMOUNT_THRESHOLD:
        score += 30; reasons.append(f"High amount ₹{req.amount:,.0f}")

    # 2. Velocity check — query txn service for recent count
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(f"{settings.TRANSACTION_SERVICE_URL}/internal/all-transactions",
                            params={"flagged_only": False, "per_page": 100},
                            headers={"X-Internal-Token": settings.INTERNAL_TOKEN})
            if r.status_code == 200:
                one_hour_ago = datetime.utcnow() - timedelta(hours=1)
                txns = r.json().get("items", [])
                recent = [t for t in txns if t["user_id"] == req.user_id
                          and datetime.fromisoformat(t["created_at"].replace("Z","")) > one_hour_ago]
                if len(recent) >= settings.MAX_TXN_PER_HOUR:
                    score += 40; reasons.append(f"High velocity: {len(recent)} txns in last hour")
                elif len(recent) >= settings.MAX_TXN_PER_HOUR // 2:
                    score += 15; reasons.append(f"Moderate velocity: {len(recent)} txns")
    except: pass

    # 3. Unusual hours (10pm–6am IST = 16:30–00:30 UTC)
    hour = datetime.utcnow().hour
    if hour >= 16 or hour <= 1:
        score += 10; reasons.append("Unusual transaction hours")

    # 4. First-time recipient
    if req.recipient_id:
        # Check in our risk events for prior transfers to this recipient
        prior = db.query(RiskEvent).filter(
            RiskEvent.user_id == req.user_id,
            RiskEvent.event_type == "transfer",
            RiskEvent.details.op('@>')(f'{{"recipient_id": "{req.recipient_id}"}}'.replace('"','\"'))
        ).count()
        if prior == 0:
            score += 20; reasons.append("First transfer to this recipient")

    score = min(score, 100.0)

    # Log risk event
    db.add(RiskEvent(id=gen_uuid(), user_id=req.user_id, event_type="score",
                     risk_score=score, details={"amount": req.amount, "reasons": reasons}))
    db.commit()

    return {"risk_score": score, "reasons": reasons, "is_high_risk": score >= settings.HIGH_RISK_THRESHOLD}

# ── Internal: create fraud case ───────────────────────────────────────────────
class FraudCaseCreate(BaseModel):
    user_id: str
    transaction_id: Optional[str] = None
    reason: str
    risk_score: float
    details: Optional[dict] = None

@app.post("/internal/cases")
async def create_case(req: FraudCaseCreate, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    case = FraudCase(id=gen_uuid(), **req.model_dump())
    db.add(case); db.commit()
    await notify("fraud_case_created", {"user_id": req.user_id, "reason": req.reason, "risk_score": req.risk_score})
    return {"id": case.id}

# ── Admin-facing fraud case management ───────────────────────────────────────
@app.get("/internal/cases")
async def list_cases(request: Request, status: str = None, page: int = 1, per_page: int = 20,
                     db: Session = Depends(get_db)):
    require_internal(request)
    q = db.query(FraudCase)
    if status: q = q.filter(FraudCase.status == status)
    total = q.count()
    items = q.order_by(FraudCase.created_at.desc()).offset((page-1)*per_page).limit(per_page).all()
    return {"total": total, "page": page,
            "items": [{"id": c.id, "user_id": c.user_id, "transaction_id": c.transaction_id,
                       "reason": c.reason, "risk_score": c.risk_score, "status": c.status,
                       "details": c.details, "resolution_notes": c.resolution_notes,
                       "created_at": c.created_at} for c in items]}

@app.put("/internal/cases/{case_id}")
async def update_case(case_id: str, request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    body = await request.json()
    case = db.query(FraudCase).filter(FraudCase.id == case_id).first()
    if not case: raise HTTPException(404, "Not found")
    case.status = body.get("status", case.status)
    case.resolution_notes = body.get("resolution_notes", case.resolution_notes)
    case.assigned_to = body.get("assigned_to", case.assigned_to)
    if body.get("status") in ["resolved", "false_positive"]:
        case.resolved_at = datetime.utcnow()
    db.commit()
    return {"message": "Updated"}

@app.get("/internal/stats")
async def fraud_stats(request: Request, db: Session = Depends(get_db)):
    require_internal(request)
    return {
        "open_cases":  db.query(func.count(FraudCase.id)).filter(FraudCase.status == "open").scalar() or 0,
        "total_cases": db.query(func.count(FraudCase.id)).scalar() or 0
    }
