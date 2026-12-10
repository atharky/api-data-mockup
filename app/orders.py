"""Pedidos ficticios deterministas: la misma semilla produce siempre los mismos datos."""
import math
import random
from datetime import datetime, timedelta

CUSTOMERS = [
    "Acme Corp", "Globex", "Initech", "Umbrella", "Hooli",
    "Stark Industries", "Wayne Enterprises", "Wonka", "Soylent", "Cyberdyne",
]
STATUSES = ["open", "closed", "cancelled"]


def _generate(count: int = 250, seed: int = 42) -> list[dict]:
    rng = random.Random(seed)
    start = datetime(2026, 1, 1)
    return [
        {
            "id": order_id,
            "customer": rng.choice(CUSTOMERS),
            "amount": round(rng.uniform(10, 2000), 2),
            "created_at": (start + timedelta(minutes=rng.randrange(365 * 24 * 60))).isoformat(),
            "status": rng.choice(STATUSES),
        }
        for order_id in range(1, count + 1)
    ]


ORDERS = _generate()


def get_page(page: int, limit: int, status: str | None = None) -> dict:
    rows = [o for o in ORDERS if status is None or o["status"] == status]
    first = (page - 1) * limit
    return {
        "data": rows[first:first + limit],
        "pagination": {
            "page": page,
            "limit": limit,
            "pages": math.ceil(len(rows) / limit),
            "total": len(rows),
        },
    }
