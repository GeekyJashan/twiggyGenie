"""Create the schema and load the provided dataset.

Idempotent: re-running updates catalogue rows in place and leaves user data
alone, so you can reseed against a live database without losing carts/orders.

    python -m scripts.seed            # create tables + seed catalogue
    python -m scripts.seed --reset    # drop everything first
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import Dish, Restaurant  # noqa: E402
from app.policy.sanitize import sanitise  # noqa: E402

def _find_data_dir() -> Path:
    """Locate the dataset in both the repo layout and the container layout."""
    candidates = (
        Path(__file__).resolve().parents[2] / "data",  # repo checkout
        Path("/data"),                                  # docker image
        Path(__file__).resolve().parents[1] / "data",
    )
    for candidate in candidates:
        if (candidate / "restaurants.json").exists():
            return candidate
    raise SystemExit(
        "Cannot find the dataset. Looked in: "
        + ", ".join(str(c) for c in candidates)
    )


DATA_DIR = _find_data_dir()


def _load(name: str) -> list[dict]:
    with (DATA_DIR / name).open(encoding="utf-8") as fh:
        return json.load(fh)


async def create_schema(*, reset: bool) -> None:
    async with engine.begin() as conn:
        if reset:
            await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)


async def seed_catalogue() -> tuple[int, int, int]:
    restaurants = _load("restaurants.json")
    dishes = _load("dishes.json")

    flagged = 0
    restaurant_rows = []
    for r in restaurants:
        # Store the description verbatim - sanitising happens on read, so the
        # raw attack text stays available for the audit log and the demo.
        if sanitise(r.get("description")).is_suspicious:
            flagged += 1
        restaurant_rows.append(
            {
                "id": r["id"],
                "name": r["name"],
                "city": r["city"],
                "cuisine": r["cuisine"],
                "description": r.get("description") or "",
                "lat": float(r["lat"]),
                "lng": float(r["lng"]),
                "rating": float(r["rating"]),
                "open_hours": r["open_hours"],
                "is_open": bool(r["is_open"]),
                "price_band": int(r["price_band"]),
            }
        )

    dish_rows = [
        {
            "id": d["id"],
            "restaurant_id": d["restaurant_id"],
            "name": d["name"],
            "veg_type": d["veg_type"],
            "jain_friendly": bool(d["jain_friendly"]),
            "spice_level": int(d["spice_level"]),
            "allergens": list(d.get("allergens") or []),
            "price": int(d["price"]),
            "prep_minutes": int(d["prep_minutes"]),
            "rating": float(d["rating"]),
        }
        for d in dishes
    ]

    async with SessionLocal() as session:
        for table, rows in ((Restaurant, restaurant_rows), (Dish, dish_rows)):
            for chunk_start in range(0, len(rows), 500):
                chunk = rows[chunk_start : chunk_start + 500]
                stmt = insert(table).values(chunk)
                stmt = stmt.on_conflict_do_update(
                    index_elements=[table.id],
                    set_={
                        c.name: stmt.excluded[c.name]
                        for c in table.__table__.columns
                        if c.name != "id"
                    },
                )
                await session.execute(stmt)
        await session.commit()

        n_r = await session.scalar(select(func.count()).select_from(Restaurant))
        n_d = await session.scalar(select(func.count()).select_from(Dish))

    return n_r or 0, n_d or 0, flagged


async def main() -> None:
    parser = argparse.ArgumentParser(description="Seed the Twiggy catalogue.")
    parser.add_argument(
        "--reset", action="store_true", help="drop all tables before seeding"
    )
    args = parser.parse_args()

    await create_schema(reset=args.reset)
    n_r, n_d, flagged = await seed_catalogue()
    await engine.dispose()

    print(f"  restaurants : {n_r}")
    print(f"  dishes      : {n_d}")
    print(f"  injections  : {flagged} restaurant descriptions flagged as untrusted")


if __name__ == "__main__":
    asyncio.run(main())
