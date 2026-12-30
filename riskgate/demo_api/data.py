"""Fixed shop data. Agents use it to know valid logins and product numbers."""

import random

_rng = random.Random(20261230)

USER_COUNT = 500
MAX_PRODUCT_ID = 400
FIRST_ORDER_ID, LAST_ORDER_ID = 10_000, 13_999
PAGE_SIZE = 20

PASSWORDS = {f"user{i:04d}": f"pw-{_rng.randrange(16**8):08x}" for i in range(USER_COUNT)}
USERS = list(PASSWORDS)

_WORDS = ("red", "blue", "steel", "wood", "small", "large", "smart", "classic")
_THINGS = ("lamp", "chair", "phone", "bottle", "desk", "bag", "clock", "shirt")
SEARCH_TERMS = _WORDS + _THINGS

# Real catalogues have gaps: about 15% of the numbers do not exist.
PRODUCTS = {
    i: {"id": i, "name": f"{_rng.choice(_WORDS)} {_rng.choice(_THINGS)}", "price": _rng.randrange(5, 500)}
    for i in range(1, MAX_PRODUCT_ID + 1)
    if _rng.random() > 0.15
}
PRODUCT_IDS = list(PRODUCTS)
PAGE_COUNT = -(-len(PRODUCT_IDS) // PAGE_SIZE)

ORDER_OWNER = {
    i: _rng.choice(USERS) for i in range(FIRST_ORDER_ID, LAST_ORDER_ID + 1) if _rng.random() > 0.10
}
ORDERS_OF: dict[str, list[int]] = {user: [] for user in USERS}
for _order, _owner in ORDER_OWNER.items():
    ORDERS_OF[_owner].append(_order)

# 40 valid codes among 10,000 possible ones.
COUPONS = {f"SAVE{n:04d}" for n in _rng.sample(range(10_000), 40)}


def token_for(user: str) -> str:
    return f"token-{user}"
