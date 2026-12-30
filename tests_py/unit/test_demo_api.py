import pytest
from fastapi.testclient import TestClient

from riskgate.demo_api import data
from riskgate.demo_api.app import app

client = TestClient(app)
USER = data.USERS[0]
ORDER = data.ORDERS_OF[USER][0]
FREE_PRODUCT_ID = next(i for i in range(1, 400) if i not in data.PRODUCTS)
FREE_ORDER_ID = next(i for i in range(data.FIRST_ORDER_ID, data.LAST_ORDER_ID) if i not in data.ORDER_OWNER)


def bearer(user):
    return {"Authorization": f"Bearer {data.token_for(user)}"}


@pytest.mark.parametrize("method, path, kwargs, status", [
    ("GET", "/status", {}, 200),
    ("POST", "/login", {"data": {"username": USER, "password": data.PASSWORDS[USER]}}, 200),
    ("POST", "/login", {"data": {"username": USER, "password": "wrong"}}, 401),
    ("POST", "/login", {"data": {"username": "nobody", "password": "x"}}, 401),
    ("GET", "/products?page=2", {}, 200),
    ("GET", "/products?page=0", {}, 422),
    ("GET", f"/products/{data.PRODUCT_IDS[0]}", {}, 200),
    ("GET", f"/products/{FREE_PRODUCT_ID}", {}, 404),
    ("GET", "/search?q=lamp", {}, 200),
    ("GET", "/search?q=", {}, 422),
    ("GET", f"/orders/{ORDER}", {"headers": bearer(USER)}, 200),
    ("GET", f"/orders/{ORDER}", {"headers": bearer(data.USERS[1])}, 403),
    ("GET", f"/orders/{ORDER}", {}, 403),
    ("GET", f"/orders/{FREE_ORDER_ID}", {"headers": bearer(USER)}, 404),
    ("POST", "/cart", {"json": {"product_id": data.PRODUCT_IDS[0], "quantity": 1}}, 200),
    ("POST", "/cart", {"json": {"product_id": data.PRODUCT_IDS[0], "quantity": 0}}, 422),
    ("POST", "/cart", {"json": {"product_id": FREE_PRODUCT_ID, "quantity": 1}}, 422),
    ("POST", "/coupons/apply", {"json": {"code": sorted(data.COUPONS)[0]}}, 200),
    ("POST", "/coupons/apply", {"json": {"code": "WRONG"}}, 400),
    ("GET", "/admin", {}, 404),
])
def test_endpoint(method, path, kwargs, status):
    assert client.request(method, path, **kwargs).status_code == status


def test_pages_cover_the_catalogue():
    pages = [client.get(f"/products?page={p}").json()["items"] for p in range(1, data.PAGE_COUNT + 1)]
    assert [item["id"] for page in pages for item in page] == data.PRODUCT_IDS
