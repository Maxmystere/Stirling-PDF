from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.exceptions import UnexpectedModelBehavior

from stirling.api import app
from stirling.api.dependencies import get_form_fill_agent
from stirling.api.routes.form_fill import MODEL_OUTPUT_UNREADABLE
from stirling.contracts import FilledFieldValue, FormFillRequest, FormFillResponse


class StubFormFillAgent:
    """Stands in for FormFillAgent so route tests don't call a model."""

    def __init__(self, response: FormFillResponse | None = None) -> None:
        self._response = response

    async def fill(self, _request: FormFillRequest) -> FormFillResponse:
        if self._response is None:
            raise UnexpectedModelBehavior("Exceeded maximum retries for output validation")
        return self._response


@pytest.fixture
def stub_agent() -> Iterator[StubFormFillAgent]:
    agent = StubFormFillAgent(FormFillResponse(filled=[FilledFieldValue(field_name="text_1", value="Jane Doe")]))
    app.dependency_overrides[get_form_fill_agent] = lambda: agent
    try:
        yield agent
    finally:
        app.dependency_overrides.pop(get_form_fill_agent, None)


_BODY = {
    "instructions": "Name Jane Doe",
    "fields": [
        {"name": "text_1", "type": "text", "label": "Name"},
        {"name": "q3", "type": "radio", "options": [{"value": "0", "label": "Yes"}]},
        {"name": "agree", "type": "checkbox", "onValue": "Yes"},
    ],
}


def test_fill_returns_the_validated_proposal(stub_agent: StubFormFillAgent) -> None:
    response = TestClient(app).post("/api/v1/form/ai/fill", json=_BODY)
    assert response.status_code == 200
    assert response.json() == {
        "filled": [{"fieldName": "text_1", "value": "Jane Doe"}],
        "rejected": [],
        "unusedDetails": [],
    }


def test_unreadable_model_output_is_a_502_with_a_stable_code(stub_agent: StubFormFillAgent) -> None:
    app.dependency_overrides[get_form_fill_agent] = lambda: StubFormFillAgent(None)
    response = TestClient(app).post("/api/v1/form/ai/fill", json=_BODY)
    assert response.status_code == 502
    assert response.json() == {"detail": MODEL_OUTPUT_UNREADABLE}


@pytest.mark.parametrize(
    "body",
    [
        {**_BODY, "instructions": ""},
        {**_BODY, "fields": []},
        {**_BODY, "fields": [{"name": "q", "type": "combobox", "options": []}]},
        {**_BODY, "fields": [{"name": "b", "type": "button"}]},
        {**_BODY, "fields": [{"name": "c", "type": "checkbox"}]},
    ],
)
def test_malformed_requests_are_rejected(stub_agent: StubFormFillAgent, body: dict[str, object]) -> None:
    assert TestClient(app).post("/api/v1/form/ai/fill", json=body).status_code == 422
