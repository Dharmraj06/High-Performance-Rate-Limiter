"""A small shop API that gives clients something realistic to do.

It knows nothing about RiskGate. Run it with:
    python -m uvicorn riskgate.demo_api.app:app --port 9000 --no-access-log
"""

from typing import Annotated

from fastapi import FastAPI, Form, Header, HTTPException, Query
from pydantic import BaseModel, Field

from riskgate.demo_api import data

# Without the documentation pages, which would answer 200 to a path scanner.
app = FastAPI(title="Demo shop", docs_url=None, redoc_url=None, openapi_url=None)

_USER_OF_TOKEN = {f"Bearer {data.token_for(user)}": user for user in data.USERS}


class CartItem(BaseModel):
    product_id: int
    quantity: int = Field(ge=1, le=20)


class CouponRequest(BaseModel):
    code: str = Field(min_length=1, max_length=40)


@app.get("/status")
async def status():
    return {"status": "ok"}


@app.post("/login")
async def login(username: Annotated[str, Form()], password: Annotated[str, Form()]):
    if data.PASSWORDS.get(username) != password:
        raise HTTPException(401, "Wrong username or password")
    return {"token": data.token_for(username)}


@app.get("/products")
async def list_products(page: Annotated[int, Query(ge=1)] = 1):
    start = (page - 1) * data.PAGE_SIZE
    ids = data.PRODUCT_IDS[start : start + data.PAGE_SIZE]
    return {"page": page, "pages": data.PAGE_COUNT, "items": [data.PRODUCTS[i] for i in ids]}


@app.get("/products/{product_id}")
async def get_product(product_id: int):
    if product_id not in data.PRODUCTS:
        raise HTTPException(404, "No such product")
    return data.PRODUCTS[product_id]


@app.get("/search")
async def search(q: Annotated[str, Query(min_length=1, max_length=100)]):
    return {"items": [p for p in data.PRODUCTS.values() if q.lower() in p["name"]][:20]}


@app.get("/orders/{order_id}")
async def get_order(order_id: int, authorization: Annotated[str | None, Header()] = None):
    owner = data.ORDER_OWNER.get(order_id)
    if owner is None:
        raise HTTPException(404, "No such order")
    if _USER_OF_TOKEN.get(authorization or "") != owner:
        raise HTTPException(403, "Not your order")
    return {"id": order_id, "owner": owner}


@app.post("/cart")
async def add_to_cart(item: CartItem):
    if item.product_id not in data.PRODUCTS:
        raise HTTPException(422, "Unknown product")
    return {"added": item.product_id, "quantity": item.quantity}


@app.post("/coupons/apply")
async def apply_coupon(request: CouponRequest):
    if request.code not in data.COUPONS:
        raise HTTPException(400, "Invalid coupon")
    return {"applied": request.code}
