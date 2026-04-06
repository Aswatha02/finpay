"""
Budget router - mounted inside transaction-service.
Fixed version that returns arrays as expected by frontend
"""
from fastapi import APIRouter, HTTPException, Depends, Request
from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime, timedelta
import uuid

router = APIRouter(prefix="/budgets", tags=["Budgets"])

# In-memory storage for budgets (replace with database in production)
_budgets = []

class BudgetCreate(BaseModel):
    category: str
    amount: float
    period: str = "monthly"
    alert_at_percent: int = 80
    rollover: bool = False
    start_date: str
    end_date: str

@router.get("/analytics")
async def budget_analytics():
    """
    Return array of budgets with analytics for frontend display.
    Frontend expects array with: category, amount, spent, remaining, percent_used, alert_at_percent
    """
    if not _budgets:
        # Return demo data if no budgets created yet
        return [
            {
                "id": "demo-1",
                "category": "Food",
                "amount": 5000.0,
                "spent": 1200.0,
                "remaining": 3800.0,
                "percent_used": 24.0,
                "alert_at_percent": 80,
                "period": "monthly"
            },
            {
                "id": "demo-2",
                "category": "Shopping",
                "amount": 3000.0,
                "spent": 2100.0,
                "remaining": 900.0,
                "percent_used": 70.0,
                "alert_at_percent": 80,
                "period": "monthly"
            },
            {
                "id": "demo-3",
                "category": "Bills",
                "amount": 4000.0,
                "spent": 800.0,
                "remaining": 3200.0,
                "percent_used": 20.0,
                "alert_at_percent": 80,
                "period": "monthly"
            }
        ]
    
    # Return created budgets with calculated analytics
    result = []
    for b in _budgets:
        spent = b.get("spent", 0.0)
        amount = b.get("amount", 1.0)
        percent_used = (spent / amount * 100) if amount > 0 else 0
        
        result.append({
            "id": b.get("id"),
            "category": b.get("category"),
            "amount": amount,
            "spent": spent,
            "remaining": amount - spent,
            "percent_used": round(percent_used, 1),
            "alert_at_percent": b.get("alert_at_percent", 80),
            "period": b.get("period", "monthly")
        })
    
    return result

@router.get("/")
async def list_budgets():
    """
    Return array of budgets.
    Frontend expects array, not object with budgets property.
    """
    if not _budgets:
        # Return same demo data for consistency
        return [
            {
                "id": "demo-1",
                "category": "Food",
                "amount": 5000.0,
                "spent": 1200.0,
                "remaining": 3800.0,
                "percent_used": 24.0,
                "alert_at_percent": 80,
                "period": "monthly"
            },
            {
                "id": "demo-2",
                "category": "Shopping",
                "amount": 3000.0,
                "spent": 2100.0,
                "remaining": 900.0,
                "percent_used": 70.0,
                "alert_at_percent": 80,
                "period": "monthly"
            }
        ]
    
    return _budgets

@router.post("/")
async def create_budget(budget: dict = None):
    """
    Create a new budget and add to storage.
    Returns the created budget object.
    """
    if budget is None:
        raise HTTPException(400, "No budget data provided")
    
    # Create budget with generated ID
    new_budget = {
        "id": str(uuid.uuid4()),
        "category": budget.get("category", "unknown"),
        "amount": float(budget.get("amount", 0.0)),
        "period": budget.get("period", "monthly"),
        "alert_at_percent": int(budget.get("alert_at_percent", 80)),
        "rollover": budget.get("rollover", False),
        "start_date": budget.get("start_date"),
        "end_date": budget.get("end_date"),
        "spent": 0.0,  # New budgets start with 0 spent
        "remaining": float(budget.get("amount", 0.0)),
        "percent_used": 0.0,
        "created_at": datetime.utcnow().isoformat()
    }
    
    # Add to storage
    _budgets.append(new_budget)
    
    return {
        "message": "Budget created successfully",
        "budget": new_budget
    }

@router.delete("/{budget_id}")
async def delete_budget(budget_id: str):
    """Delete a budget by ID"""
    global _budgets
    original_len = len(_budgets)
    _budgets = [b for b in _budgets if b.get("id") != budget_id]
    
    if len(_budgets) == original_len:
        raise HTTPException(404, "Budget not found")
    
    return {"message": "Budget deleted successfully"}

@router.get("/summary")
async def budget_summary():
    """Return overall budget summary"""
    total_budget = sum(b.get("amount", 0) for b in _budgets) if _budgets else 12000.0
    total_spent = sum(b.get("spent", 0) for b in _budgets) if _budgets else 4100.0
    
    return {
        "total_budget": total_budget,
        "total_spent": total_spent,
        "total_remaining": total_budget - total_spent,
        "overall_percent": round((total_spent / total_budget * 100), 1) if total_budget > 0 else 0,
        "budget_count": len(_budgets) if _budgets else 3
    }
