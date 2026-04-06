#!/bin/bash
# FinPay — Redeploy script (run after code changes)
# Usage: ./scripts/deploy.sh [service-name|all]

set -e
cd /home/ubuntu/finpay-ms

SERVICE=${1:-all}

echo "Deploying FinPay Microservices..."

if [ "$SERVICE" = "all" ]; then
  echo "→ Rebuilding all services..."
  docker compose up -d --build
else
  echo "→ Rebuilding $SERVICE..."
  docker compose up -d --build $SERVICE
fi

echo "→ Waiting for health checks..."
sleep 15

echo "→ Service status:"
docker compose ps

echo ""
echo "→ Health check:"
curl -s http://localhost/health | python3 -m json.tool 2>/dev/null || echo "Gateway not yet ready"

echo ""
echo "✓ Deployment complete"
echo ""
echo "Useful commands:"
echo "  docker compose logs -f auth-service"
echo "  docker compose logs -f transaction-service"
echo "  docker compose restart fraud-service"
echo "  docker compose ps"
