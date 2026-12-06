"""API fictícia usada para demonstrar e testar o extrator."""

import os
import sqlite3

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.security import HTTPBearer
from pydantic import BaseModel


app = FastAPI(title="Pedidos")
router = APIRouter(prefix="/orders", tags=["pedidos"])
security = HTTPBearer()
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///orders.db")


class OrderCreate(BaseModel):
    customer_id: int
    item: str
    quantity: int = 1


class OrderResponse(BaseModel):
    id: int
    status: str


def current_user(token=Depends(security)):
    return {"id": 1}


@router.post("", response_model=OrderResponse, status_code=201)
def create_order(payload: OrderCreate, user=Depends(current_user)):
    """Cria um pedido."""
    if payload.quantity <= 0:
        raise HTTPException(status_code=422, detail="Quantidade inválida")
    connection = sqlite3.connect("orders.db")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY, status TEXT)"
    )
    httpx.post("https://billing.example.com/invoices", json=payload.model_dump())
    return OrderResponse(id=1, status="created")


@router.get("/{order_id}", response_model=OrderResponse)
def get_order(order_id: int):
    return OrderResponse(id=order_id, status="created")


app.include_router(router, prefix="/api/v1")
