from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    SERVICE_NAME: str = "auth-service"
    DATABASE_URL: str = ""
    SECRET_KEY: str = "change-me-auth-secret-key-32chars-minimum"
    INTERNAL_TOKEN: str = "internal-service-secret-token"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    MAX_FAILED_LOGIN_ATTEMPTS: int = 5
    
    # URLs of other services (internal Docker network)
    ADMIN_SERVICE_URL: str = "http://admin-service:8006"
    NOTIFICATION_SERVICE_URL: str = "http://notification-service:8005"
    USER_SERVICE_URL: str = "http://user-service:8002"
    
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""

    class Config:
        env_file = ".env"

settings = Settings()
