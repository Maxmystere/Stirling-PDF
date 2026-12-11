from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic_ai.exceptions import UnexpectedModelBehavior

from stirling.agents import FormFillAgent
from stirling.api.dependencies import get_form_fill_agent
from stirling.contracts import FormFillRequest, FormFillResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/form/ai", tags=["form-fill"])

# Stable code the caller can key its message on; the model's raw output is never echoed back.
MODEL_OUTPUT_UNREADABLE = "modelOutputUnreadable"


@router.post("/fill", response_model=FormFillResponse)
async def fill_form(
    request: FormFillRequest,
    agent: Annotated[FormFillAgent, Depends(get_form_fill_agent)],
) -> FormFillResponse:
    """Propose values for the supplied fields; the PDF itself is never touched."""
    try:
        return await agent.fill(request)
    except UnexpectedModelBehavior as exc:
        logger.warning("[form-fill] model output unusable after retries: %s", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=MODEL_OUTPUT_UNREADABLE) from exc
