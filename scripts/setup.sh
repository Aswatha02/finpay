#!/bin/bash
# FinPay Microservices — EC2 Setup Script
# Run on a fresh Ubuntu 22.04 EC2 instance (t3.medium minimum)
# Usage: chmod +x setup.sh && sudo ./setup.sh

set -e

echo "=============================================="
echo "  FinPay Microservices — EC2 Setup"
echo "=============================================="

# ── 1. Update system ──────────────────────────────
echo "[1/6] Updating system..."
apt-get update -y && apt-get upgrade -y

# ── 2. Install Docker + Docker Compose ───────────
echo "[2/6] Installing Docker..."
apt-get install -y ca-certificates curl gnupg lsb-release ufw

# Docker GPG key
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
chmod a+r /etc/apt/keyrings/docker.gpg

echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
  https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" \
  | tee /etc/apt/sources.list.d/docker.list > /dev/null

apt-get update -y
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# Add ubuntu user to docker group
usermod -aG docker ubuntu
systemctl enable docker
systemctl start docker

echo "✓ Docker $(docker --version | cut -d' ' -f3) installed"
echo "✓ Docker Compose $(docker compose version | cut -d' ' -f4) installed"

# ── 3. Configure firewall ─────────────────────────
echo "[3/6] Configuring firewall..."
ufw default deny incoming
ufw default allow outgoing
ufw allow ssh
ufw allow http
ufw allow https
ufw --force enable
echo "✓ Firewall configured"

# ── 4. Create app directory ───────────────────────
echo "[4/6] Setting up app directory..."
APP_DIR="/home/ubuntu/finpay-ms"
mkdir -p $APP_DIR
chown ubuntu:ubuntu $APP_DIR

# ── 5. Create .env file ───────────────────────────
echo "[5/6] Creating .env template..."
if [ ! -f "$APP_DIR/.env" ]; then
  INTERNAL_TOKEN=$(python3 -c "import secrets; print(secrets.token_hex(32))")
  DB_PASSWORD=$(python3 -c "import secrets; print(secrets.token_hex(16))")
  AUTH_SECRET=$(python3 -c "import secrets; print(secrets.token_hex(32))")

  cat > $APP_DIR/.env << ENV
INTERNAL_TOKEN=${INTERNAL_TOKEN}
DB_PASSWORD=${DB_PASSWORD}
AUTH_SECRET_KEY=${AUTH_SECRET}

SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=
SMTP_PASSWORD=

AWS_ACCESS_KEY_ID=
AWS_SECRET_ACCESS_KEY=
AWS_REGION=ap-south-1
S3_BUCKET=finpay-kyc-docs
USE_S3=false

DAILY_LIMIT_BASIC=10000
DAILY_LIMIT_FULL=100000
MIN_AMOUNT=1
MAX_SINGLE=50000
MAX_TXN_PER_HOUR=10
FRAUD_AMOUNT_THRESHOLD=25000
ENV
  chmod 600 $APP_DIR/.env
  chown ubuntu:ubuntu $APP_DIR/.env
  echo "✓ .env created — EDIT /home/ubuntu/finpay-ms/.env before starting!"
fi

# ── 6. Install admin user creator script ─────────
echo "[6/6] Creating admin setup script..."
cat > $APP_DIR/create_admin.sh << 'BASH'
#!/bin/bash
# Creates the first admin user in the auth + user services
# Run after: docker compose up -d

set -e
cd /home/ubuntu/finpay-ms

echo "Creating admin user..."
read -p "Email: " EMAIL
read -p "Username: " USERNAME
read -p "Full Name: " FULLNAME
read -p "Phone: " PHONE
read -s -p "Password: " PASSWORD
echo

# Generate UUID
USER_ID=$(python3 -c "import uuid; print(str(uuid.uuid4()))")

# 1. Create profile in user-service DB
docker compose exec -T user-db psql -U finpay -d user_db << SQL
INSERT INTO user_profiles (id, email, phone, username, full_name, account_number, upi_id, kyc_status, kyc_tier, is_active)
VALUES (
  '${USER_ID}',
  '${EMAIL}',
  '${PHONE}',
  '${USERNAME}',
  '${FULLNAME}',
  '$(python3 -c "import random,string; print(''.join(random.choices(string.digits,k=12)))")',
  '${USERNAME}finpay@finpay',
  'approved',
  'full',
  true
) ON CONFLICT DO NOTHING;
SQL

# 2. Create credentials in auth-service
HASHED=$(python3 -c "from passlib.context import CryptContext; ctx=CryptContext(schemes=['bcrypt']); print(ctx.hash('${PASSWORD}'))")
docker compose exec -T auth-db psql -U finpay -d auth_db << SQL
INSERT INTO auth_users (id, email, hashed_password, role, is_active)
VALUES (
  '${USER_ID}',
  '${EMAIL}',
  '${HASHED}',
  'admin',
  true
) ON CONFLICT DO NOTHING;
SQL

echo ""
echo "✓ Admin user created: ${EMAIL}"
echo "  Login at http://$(curl -s http://169.254.169.254/latest/meta-data/public-ipv4 2>/dev/null || echo 'YOUR_EC2_IP')"
BASH
chmod +x $APP_DIR/create_admin.sh
chown ubuntu:ubuntu $APP_DIR/create_admin.sh

echo ""
echo "=============================================="
echo "  Setup Complete!"
echo "=============================================="
echo ""
echo "NEXT STEPS:"
echo ""
echo "1. Upload your project files:"
echo "   scp -r -i key.pem finpay-ms/ ubuntu@YOUR_IP:/home/ubuntu/"
echo ""
echo "2. Edit environment variables:"
echo "   nano /home/ubuntu/finpay-ms/.env"
echo ""
echo "3. Start all services:"
echo "   cd /home/ubuntu/finpay-ms"
echo "   docker compose up -d --build"
echo ""
echo "4. Wait ~30s then create admin user:"
echo "   ./create_admin.sh"
echo ""
echo "5. Check all services are healthy:"
echo "   docker compose ps"
echo "   curl http://localhost/health"
echo ""
echo "6. View logs:"
echo "   docker compose logs -f [service-name]"
echo ""
