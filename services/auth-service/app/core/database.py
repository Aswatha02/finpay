from sqlalchemy import create_engine, Column, String, Boolean, Integer, DateTime, Enum as SAEnum
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import func
from app.core.config import settings
import enum

engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True, pool_size=5)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

class UserRole(str, enum.Enum):
    USER  = "user"
    ADMIN = "admin"

class AuthUser(Base):
    __tablename__ = "auth_users"
    id                    = Column(String, primary_key=True)
    email                 = Column(String, unique=True, nullable=False, index=True)
    hashed_password       = Column(String, nullable=False)
    role                  = Column(SAEnum(UserRole), default=UserRole.USER)
    is_active             = Column(Boolean, default=False)   # False until email verified
    is_locked             = Column(Boolean, default=False)
    failed_login_attempts = Column(Integer, default=0)
    mfa_enabled           = Column(Boolean, default=False)
    otp_code              = Column(String, nullable=True)
    otp_expires_at        = Column(DateTime, nullable=True)
    last_login_ip         = Column(String, nullable=True)
    last_login_device     = Column(String, nullable=True)
    last_login_at         = Column(DateTime, nullable=True)
    created_at            = Column(DateTime, server_default=func.now())

class LoginHistory(Base):
    __tablename__ = "login_history"
    id             = Column(String, primary_key=True)
    user_id        = Column(String, nullable=False, index=True)
    ip_address     = Column(String, nullable=True)
    device_info    = Column(String, nullable=True)
    success        = Column(Boolean, default=True)
    failure_reason = Column(String, nullable=True)
    created_at     = Column(DateTime, server_default=func.now())

class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    id         = Column(String, primary_key=True)
    user_id    = Column(String, nullable=False, index=True)
    token_hash = Column(String, nullable=False)
    is_revoked = Column(Boolean, default=False)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, server_default=func.now())
