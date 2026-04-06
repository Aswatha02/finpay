#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
#  FinPay — AWS EC2 Deployment Script
#  Run this on your EC2 instance after cloning the repository
# ─────────────────────────────────────────────────────────────────────────────

set -e  # Exit on error

echo "🚀 FinPay AWS EC2 Deployment Script"
echo "===================================="

# Check if running as root (not recommended)
if [ "$EUID" -eq 0 ]; then
   echo "⚠️  Warning: Running as root. It's better to use a regular user with sudo access."
fi

# Check if Docker is installed
if ! command -v docker &> /dev/null; then
    echo "❌ Docker not found. Installing Docker..."
    
    # Update package list
    sudo apt-get update
    
    # Install prerequisites
    sudo apt-get install -y apt-transport-https ca-certificates curl gnupg lsb-release
    
    # Add Docker's official GPG key
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /usr/share/keyrings/docker-archive-keyring.gpg
    
    # Add Docker repository
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/docker-archive-keyring.gpg] https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
    
    # Install Docker
    sudo apt-get update
    sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
    
    # Start Docker
    sudo systemctl start docker
    sudo systemctl enable docker
    
    # Add current user to docker group
    sudo usermod -aG docker $USER
    
    echo "✅ Docker installed. Please log out and back in for group changes to take effect."
    echo "   Then run this script again."
    exit 0
fi

# Check if docker compose is available
if ! docker compose version &> /dev/null; then
    echo "❌ Docker Compose plugin not found. Installing..."
    sudo apt-get update
    sudo apt-get install -y docker-compose-plugin
    echo "✅ Docker Compose installed"
fi

echo ""
echo "📋 Checking prerequisites..."

# Check if .env.aws exists
if [ ! -f .env.aws ]; then
    echo "❌ .env.aws file not found!"
    echo ""
    echo "Please create .env.aws from the example file:"
    echo "   cp .env.aws.example .env.aws"
    echo "   nano .env.aws  # Edit with your values"
    echo ""
    echo "Required values to set:"
    echo "   - AUTH_SECRET_KEY (random string for JWT)"
    echo "   - INTERNAL_TOKEN (random string for services)"
    echo "   - DB_PASSWORD (strong database password)"
    exit 1
fi

echo "✅ .env.aws found"

# Check if secrets are still default
if grep -q "your-super-secret-jwt-key-change-this-in-production" .env.aws; then
    echo "❌ SECURITY WARNING: Default AUTH_SECRET_KEY detected!"
    echo "   Please change AUTH_SECRET_KEY in .env.aws"
    exit 1
fi

if grep -q "internal-service-secret-token-change-this" .env.aws; then
    echo "❌ SECURITY WARNING: Default INTERNAL_TOKEN detected!"
    echo "   Please change INTERNAL_TOKEN in .env.aws"
    exit 1
fi

if grep -q "your-strong-db-password-here" .env.aws; then
    echo "❌ SECURITY WARNING: Default DB_PASSWORD detected!"
    echo "   Please change DB_PASSWORD in .env.aws"
    exit 1
fi

echo "✅ Secrets appear to be configured"

# Create required directories
echo ""
echo "📁 Creating directories..."
mkdir -p logs
mkdir -p uploads/kyc
chmod 755 uploads
chmod 755 uploads/kyc

# Check available ports
echo ""
echo "🔍 Checking ports..."
for port in 80 8001 8002 8003 8004 8005 8006 5432 5433 5434 5435 5436 5437; do
    if netstat -tuln 2>/dev/null | grep -q ":$port " || ss -tuln 2>/dev/null | grep -q ":$port "; then
        echo "⚠️  Warning: Port $port is already in use"
    fi
done

echo ""
echo "🛑 Stopping any existing containers..."
docker compose -f docker-compose.aws.yml down --remove-orphans 2>/dev/null || true

# Clean up old images to free space (optional)
echo ""
echo "🧹 Cleaning up old Docker images..."
docker image prune -f 2>/dev/null || true

echo ""
echo "🏗️  Building and starting services..."
echo "   This may take 5-10 minutes on first run..."
echo ""

# Build and start
docker compose -f docker-compose.aws.yml up -d --build

echo ""
echo "⏳ Waiting for services to be healthy..."
echo "   (Checking health endpoints...)"

# Wait for services with timeout
MAX_WAIT=300  # 5 minutes
WAITED=0
HEALTHY=false

while [ $WAITED -lt $MAX_WAIT ]; do
    # Check gateway health
    if curl -s http://localhost/health 2>/dev/null | grep -q "gateway"; then
        HEALTHY=true
        break
    fi
    
    echo "   Waiting... ($WAITED seconds)"
    sleep 10
    WAITED=$((WAITED + 10))
done

if [ "$HEALTHY" = false ]; then
    echo ""
    echo "⚠️  Services are taking longer than expected to start"
    echo "   Checking individual service health..."
    docker compose -f docker-compose.aws.yml ps
    echo ""
    echo "   You can check logs with: docker compose -f docker-compose.aws.yml logs -f"
    exit 1
fi

echo ""
echo "✅ FinPay is running!"
echo ""
echo "🌐 Access your application:"
echo "   - Main App: http://$(curl -s ifconfig.me 2>/dev/null || echo 'YOUR_EC2_IP')"
echo "   - API Docs: http://$(curl -s ifconfig.me 2>/dev/null || echo 'YOUR_EC2_IP')/docs"
echo ""
echo "📝 Useful commands:"
echo "   View logs:     docker compose -f docker-compose.aws.yml logs -f"
echo "   Stop:          docker compose -f docker-compose.aws.yml down"
echo "   Restart:       docker compose -f docker-compose.aws.yml restart"
echo "   Update:        docker compose -f docker-compose.aws.yml pull && docker compose -f docker-compose.aws.yml up -d"
echo ""
echo "🔒 Security reminder:"
echo "   - Make sure your EC2 security group allows port 80 (and 443 if using HTTPS)"
echo "   - Consider setting up a domain name with SSL (see README-AWS.md)"
echo ""
