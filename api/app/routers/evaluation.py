"""The test-token contract the graders' harness depends on.

    POST /api/eval/token
    {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    -> {"token": "..."}

Each call creates a *fresh* user, so two concurrent test runs never share a
cart. The returned token is the MCP bearer token.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.accounts import create_user
from app.deps import SessionDep, http_error
from app.policy import PolicyViolation
from app.schemas import EvalTokenIn
from app.security import issue_token
from app.serializers import profile_out

router = APIRouter(prefix="/api/eval", tags=["eval"])


@router.post("/token")
async def create_eval_token(body: EvalTokenIn, session: SessionDep) -> dict:
    try:
        user = await create_user(
            session,
            display_name="Eval User",
            city=body.city,
            address_line="Test Address",
            diet=body.diet,
            allergens=body.allergens,
            budget=body.budget,
            is_eval=True,
        )
    except PolicyViolation as exc:
        raise http_error(exc) from exc

    token = await issue_token(session, user, label="eval")
    await session.commit()

    # "token" is the contract; the rest is a convenience for debugging.
    return {
        "token": token,
        "user_id": user.id,
        "profile": profile_out(user).model_dump(),
        "mcp_endpoint": "/mcp",
    }
