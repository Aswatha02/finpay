from sqlalchemy import create_engine, Column, String, Float, Boolean, DateTime, Enum as SAEnum, Text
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

class KYCStatus(str, enum.Enum):
    NOT_SUBMITTED = "not_submitted"
    PENDING       = "pending"
    UNDER_REVIEW  = "under_review"
    APPROVED      = "approved"
    REJECTED      = "rejected"

class KYCTier(str, enum.Enum):
    NONE  = "none"
    BASIC = "basic"
    FULL  = "full"

class KYCDocType(str, enum.Enum):
    PASSPORT        = "passport"
    AADHAAR         = "aadhaar"
    PAN             = "pan"
    DRIVING_LICENSE = "driving_license"
    VOTER_ID        = "voter_id"

class UserProfile(Base):
    __tablename__ = "user_profiles"
    id             = Column(String, primary_key=True)
    email          = Column(String, unique=True, nullable=False, index=True)
    phone          = Column(String, unique=True, nullable=False)
    username       = Column(String, unique=True, nullable=False, index=True)
    full_name      = Column(String, nullable=False)
    account_number = Column(String, unique=True)
    upi_id         = Column(String, unique=True)
    kyc_status     = Column(SAEnum(KYCStatus, name="kycstatus", create_type=False), default=KYCStatus.NOT_SUBMITTED)
    kyc_tier       = Column(SAEnum(KYCTier, name="kyctier", create_type=False), default=KYCTier.NONE)
    transaction_pin_hash = Column(String, nullable=True)
    is_active      = Column(Boolean, default=True)
    created_at     = Column(DateTime, server_default=func.now())
    updated_at     = Column(DateTime, server_default=func.now(), onupdate=func.now())

class BankAccount(Base):
    __tablename__ = "bank_accounts"
    id                  = Column(String, primary_key=True)
    user_id             = Column(String, nullable=False, index=True)
    account_holder_name = Column(String, nullable=False)
    account_number      = Column(String, nullable=False)
    ifsc_code           = Column(String, nullable=False)
    bank_name           = Column(String, nullable=False)
    upi_id              = Column(String, nullable=True)
    is_primary          = Column(Boolean, default=False)
    is_verified         = Column(Boolean, default=True)
    created_at          = Column(DateTime, server_default=func.now())

class KYCDocument(Base):
    __tablename__ = "kyc_documents"
    id               = Column(String, primary_key=True)
    user_id          = Column(String, nullable=False, index=True)
    doc_type         = Column(SAEnum(KYCDocType), nullable=False)
    doc_number       = Column(String, nullable=True)
    file_path        = Column(String, nullable=False)
    selfie_path      = Column(String, nullable=True)
    status           = Column(SAEnum(KYCStatus), default=KYCStatus.PENDING)
    rejection_reason = Column(Text, nullable=True)
    admin_notes      = Column(Text, nullable=True)
    expires_at       = Column(DateTime, nullable=True)
    reviewed_by      = Column(String, nullable=True)
    reviewed_at      = Column(DateTime, nullable=True)
    created_at       = Column(DateTime, server_default=func.now())

class Beneficiary(Base):
    __tablename__ = "beneficiaries"
    id                  = Column(String, primary_key=True)
    user_id             = Column(String, nullable=False, index=True)
    beneficiary_user_id = Column(String, nullable=True)
    username            = Column(String, nullable=False)
    nickname            = Column(String, nullable=True)
    created_at          = Column(DateTime, server_default=func.now())
