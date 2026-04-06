# Shared utilities used across all microservices
# Each service copies/mounts this as needed

from datetime import datetime, timedelta
from typing import Optional
from jose import JWTError, jwt
from passlib.context import CryptContext
import pyotp, secrets, string, uuid

# ── Password ──────────────────────────────────────────────────────────────────
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def hash_password(password: str) -> str:
    return pwd_context.hash(password)

def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)

# ── JWT ───────────────────────────────────────────────────────────────────────
ALGORITHM = "HS256"

def create_access_token(data: dict, secret: str, expires_minutes: int = 30) -> str:
    payload = {**data, "exp": datetime.utcnow() + timedelta(minutes=expires_minutes), "type": "access"}
    return jwt.encode(payload, secret, algorithm=ALGORITHM)

def create_refresh_token(data: dict, secret: str, expires_days: int = 7) -> str:
    payload = {**data, "exp": datetime.utcnow() + timedelta(days=expires_days), "type": "refresh"}
    return jwt.encode(payload, secret, algorithm=ALGORITHM)

def decode_token(token: str, secret: str) -> Optional[dict]:
    try:
        return jwt.decode(token, secret, algorithms=[ALGORITHM])
    except JWTError:
        return None

# ── Generators ────────────────────────────────────────────────────────────────
def gen_uuid() -> str:
    return str(uuid.uuid4())

def generate_otp() -> str:
    return ''.join(secrets.choice(string.digits) for _ in range(6))

def generate_transaction_ref() -> str:
    return "TXN" + ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(12))

def generate_account_number() -> str:
    return ''.join(secrets.choice(string.digits) for _ in range(12))

def generate_upi_id(username: str) -> str:
    clean = ''.join(c for c in username.lower() if c.isalnum())[:8]
    suffix = ''.join(secrets.choice(string.digits) for _ in range(4))
    return f"{clean}{suffix}@finpay"

# ── HTTP client helper (service-to-service calls) ─────────────────────────────
import httpx

async def service_get(url: str, token: str = None) -> dict:
    headers = {"X-Internal-Token": token or ""} if token else {}
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(url, headers=headers)
        r.raise_for_status()
        return r.json()

async def service_post(url: str, data: dict, token: str = None) -> dict:
    headers = {"X-Internal-Token": token or ""}
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(url, json=data, headers=headers)
        r.raise_for_status()
        return r.json()
