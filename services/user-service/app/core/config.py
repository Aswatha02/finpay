from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    SERVICE_NAME: str = "user-service"
    DATABASE_URL: str = ""
    INTERNAL_TOKEN: str = "internal-service-secret-token"
    AUTH_SERVICE_URL: str = "http://auth-service:8001"
    NOTIFICATION_SERVICE_URL: str = "http://notification-service:8005"
    KYC_UPLOAD_DIR: str = "/uploads/kyc"
    AWS_ACCESS_KEY_ID: str = ""
    AWS_SECRET_ACCESS_KEY: str = ""
    AWS_REGION: str = "ap-south-1"
    S3_BUCKET: str = "finpay-kyc-docs"
    USE_S3: bool = False

    class Config:
        env_file = ".env"

settings = Settings()
