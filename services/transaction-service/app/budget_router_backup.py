"""
Budget router - mounted inside transaction-service.
Simple version for testing
"""
from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/budgets", tags=["Budgets"])

@router.get("/analytics")
async def budget_analytics():
    """Simple budget analytics for testing"""
    return {
        "current_balance": 10000.0,
        "monthly_spending": 2500.0,
        "month_start": "2026-04-01T00:00:00",
        "current_date": "2026-04-05T00:00:00",
        "spending_by_category": [
            {"category": "food", "amount": 800.0},
            {"category": "transport", "amount": 400.0},
            {"category": "entertainment", "amount": 300.0}
        ]
    }

@router.get("/")
async def list_budgets():
    """Simple budget list for testing"""
    return {
        "budgets": [
            {
                "id": "test-1",
                "category": "food",
                "amount": 5000.0,
                "period": "monthly",
                "spent": 1200.0,
                "remaining": 3800.0
            }
        ]
    }

@router.post("/")
async def create_budget():
    """Simple budget creation for testing"""
    return {
        "message": "Budget created",
        "id": "test-new"
    }

# Routes defined and registered in main.py after Budget model is declared

@router.get("/analytics")
async def budget_analytics(request: Request):
    """Get budget analytics for current user"""
    user = await get_current_user_budget(request)
    
    # Get user's wallet and transactions for budget analysis
    from sqlalchemy import func
    from app.main import get_or_create_wallet, Transaction, TxnStatus, get_db
    
    db = next(get_db())
    
    wallet = get_or_create_wallet(db, user["user_id"])
    
    # Calculate monthly spending
    from datetime import datetime, timedelta
    now = datetime.utcnow()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    
    monthly_spending = db.query(func.sum(Transaction.amount)).filter(
        Transaction.user_id == user["user_id"],
        Transaction.type == "transfer_sent",
        Transaction.status == TxnStatus.COMPLETED,
        Transaction.created_at >= month_start
    ).scalar() or 0.0
    
    # Get budget categories (simplified - using transaction categories)
    category_spending = db.query(
        Transaction.category,
        func.sum(Transaction.amount).label("total")
    ).filter(
        Transaction.user_id == user["user_id"],
        Transaction.type == "transfer_sent", 
        Transaction.status == TxnStatus.COMPLETED,
        Transaction.created_at >= month_start
    ).group_by(Transaction.category).all()
    
    return {
        "current_balance": wallet.balance,
        "monthly_spending": monthly_spending,
        "month_start": month_start.isoformat(),
        "current_date": now.isoformat(),
        "spending_by_category": [
            {"category": cat.category, "amount": float(cat.total)} 
            for cat in category_spending
        ]
    }

@router.post("/")
async def create_budget(request: Request, budget: BudgetCreate):
    """Create a new budget"""
    user = await get_current_user_budget(request)
    
    # For now, just return success - budget logic would need Budget model
    return {
        "message": "Budget created",
        "category": budget.category,
        "amount": budget.amount,
        "period": budget.period
    }

@router.get("/")
async def list_budgets(request: Request):
    """List user budgets"""
    user = await get_current_user_budget(request)
    
    # Get database session
    from app.main import get_db
    db = next(get_db())
    
    # Return mock budget data for now
    return {
        "budgets": [
            {
                "id": gen_uuid(),
                "category": "food",
                "amount": 5000.0,
                "period": "monthly",
                "spent": 1200.0,
                "remaining": 3800.0
            },
            {
                "id": gen_uuid(),
                "category": "transport", 
                "amount": 2000.0,
                "period": "monthly",
                "spent": 800.0,
                "remaining": 1200.0
            }
        ]
    }
