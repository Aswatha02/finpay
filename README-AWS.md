# FinPay AWS EC2 Deployment Guide

Complete guide for deploying FinPay to AWS EC2 with Docker.

## Prerequisites

- AWS account
- EC2 instance (recommended: t3.medium or larger, Ubuntu 22.04 LTS)
- Domain name (optional, for HTTPS)
- 8GB+ free disk space

## Free Tier Deployment (t2.micro/t3.micro)

For demo/testing on AWS Free Tier (1GB RAM):

### 1. Launch Free Tier Instance

```bash
1. Launch Ubuntu 22.04 LTS
2. Instance type: t2.micro or t3.micro (free tier eligible)
3. Security group:
   - SSH (22) from My IP
   - HTTP (80) from Anywhere
4. Storage: 8 GB gp2 (free tier includes 30GB)
5. Click Launch
```

### 2. Deploy with Free Tier Compose

```bash
# After cloning and setting up .env.aws
docker compose -f docker-compose.aws-free.yml up -d --build
```

**What's different in free tier:**
- Single shared PostgreSQL database (instead of 6 separate)
- No fraud service (runs in-app logic only)
- No admin service (admin functions disabled)
- Memory limits on all containers (fits in 1GB RAM)

### 3. Limitations

- Slower performance
- Not suitable for production load
- Good for demo/presentation only

---

## Standard Deployment (t3.medium+)

For production use with full services.

### 1. Launch EC2 Instance

```bash
# In AWS Console:
1. Launch Ubuntu 22.04 LTS (t3.medium or larger)
2. Security Group rules:
   - SSH (22) from your IP
   - HTTP (80) from anywhere
   - HTTPS (443) from anywhere (optional)
3. Use an existing key pair or create new
4. Launch and note the public IP
```

### 2. Connect to EC2

```bash
ssh -i your-key.pem ubuntu@YOUR_EC2_IP
```

### 3. Clone Repository

```bash
cd ~
git clone https://github.com/YOUR_USERNAME/finpay.git
cd finpay
```

### 4. Configure Environment

```bash
# Copy example config
cp .env.aws.example .env.aws

# Edit with your values
nano .env.aws
```

**Required changes:**
```bash
AUTH_SECRET_KEY=$(openssl rand -hex 32)  # Generate random JWT secret
INTERNAL_TOKEN=$(openssl rand -hex 16)    # Generate random internal token
DB_PASSWORD=YourStrongPassword123!       # Set strong DB password
```

### 5. Deploy

```bash
chmod +x deploy-aws.sh
./deploy-aws.sh
```

The script will:
- Install Docker (if not present)
- Build all services
- Start containers
- Check health

### 6. Access Application

```
http://YOUR_EC2_IP
```

## Configuration Details

### Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `AUTH_SECRET_KEY` | Yes | - | JWT signing key (32+ chars) |
| `INTERNAL_TOKEN` | Yes | - | Service-to-service auth |
| `DB_PASSWORD` | Yes | - | PostgreSQL password |
| `SMTP_HOST` | No | - | Email server |
| `SMTP_USER` | No | - | Email username |
| `SMTP_PASSWORD` | No | - | Email password |
| `USE_S3` | No | false | Store KYC docs in S3 |

### Service Ports

| Service | Port | Purpose |
|---------|------|---------|
| Nginx Gateway | 80/443 | Web frontend & API |
| Auth Service | 8001 | Authentication |
| User Service | 8002 | Users, KYC, Bank |
| Transaction | 8003 | Payments, transfers |
| Fraud Service | 8004 | Fraud detection |
| Notification | 8005 | Alerts, emails |
| Admin Service | 8006 | Admin dashboard |

## HTTPS Setup (Recommended)

### Option A: Let's Encrypt (Free)

```bash
# Edit docker-compose.aws.yml
# Uncomment certbot service

# Set your domain in .env.aws:
DOMAIN=yourdomain.com

# Run certbot manually first time:
docker run -it --rm \
  -v finpay_certbot-data:/etc/letsencrypt \
  -v finpay_certbot-www:/var/www/certbot \
  -p 80:80 \
  certbot/certbot certonly --standalone \
  -d yourdomain.com -d www.yourdomain.com

# Restart
docker compose -f docker-compose.aws.yml restart
```

### Option B: AWS Certificate Manager + Load Balancer

Use AWS ALB with ACM certificate (more complex, better for production).

## Maintenance

### Update Application

```bash
cd ~/finpay
git pull
docker compose -f docker-compose.aws.yml up -d --build
```

### View Logs

```bash
# All services
docker compose -f docker-compose.aws.yml logs -f

# Specific service
docker compose -f docker-compose.aws.yml logs -f auth-service
```

### Backup Database

```bash
# Auth DB
docker exec finpay_auth-db pg_dump -U finpay auth_db > backup_auth.sql

# All databases
mkdir -p backups
docker exec finpay_auth-db pg_dump -U finpay auth_db > backups/auth.sql
docker exec finpay_user-db pg_dump -U finpay user_db > backups/user.sql
docker exec finpay_txn-db pg_dump -U finpay txn_db > backups/txn.sql
docker exec finpay_fraud-db pg_dump -U finpay fraud_db > backups/fraud.sql
docker exec finpay_notif-db pg_dump -U finpay notif_db > backups/notif.sql
docker exec finpay_admin-db pg_dump -U finpay admin_db > backups/admin.sql
```

### Monitor Resources

```bash
# Container stats
docker stats

# Disk usage
df -h

# Memory
top
```

## Troubleshooting

### Port Conflicts

```bash
# Check what's using port 80
sudo netstat -tuln | grep :80

# Kill process or change port in docker-compose.aws.yml
```

### Services Won't Start

```bash
# Check logs
docker compose -f docker-compose.aws.yml logs

# Check status
docker compose -f docker-compose.aws.yml ps

# Restart specific service
docker compose -f docker-compose.aws.yml restart auth-service
```

### Database Connection Issues

```bash
# Check if DB containers are running
docker ps | grep db

# Check DB logs
docker logs finpay_auth-db
```

### Out of Disk Space

```bash
# Clean up Docker
docker system prune -a -f --volumes

# Check disk usage
df -h
```

## Security Checklist

- [ ] Changed default secrets in `.env.aws`
- [ ] Security group restricts SSH to your IP only
- [ ] Disabled password login (use key pairs only)
- [ ] Set up UFW firewall (optional but recommended)
- [ ] Enabled HTTPS (production requirement)
- [ ] Regular security updates: `sudo apt update && sudo apt upgrade`

## Cost Optimization

- **Instance**: Use t3.medium ($0.0416/hr) minimum
- **Storage**: 20GB gp3 EBS (~$1.60/month)
- **Data Transfer**: First 100GB/month free
- **Shut down**: When not testing, stop the EC2 instance

**Estimated monthly cost**: $35-50 for t3.medium always running

## Support

- Check logs: `docker compose -f docker-compose.aws.yml logs`
- Open issues on GitHub
- Review [README.md](README.md) for general usage
