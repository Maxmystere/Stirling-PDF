from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from stirling.agents.form_fill import (
    FormFillAgent,
    ModelValue,
    _FieldAssignment,
    _FormFillOutput,
    build_prompt,
    render_field,
    validate_assignments,
)
from stirling.config import AppSettings
from stirling.contracts import (
    CheckboxFormField,
    ChoiceFormField,
    FieldOption,
    FillableFormField,
    FilledFieldValue,
    FormFillRequest,
    RejectedFieldValue,
    RejectionReason,
    TextFormField,
)
from stirling.services import build_runtime
from stirling.services.runtime import AppRuntime

NAME = TextFormField(name="text_1", label="Full name", nearby_text="Name of applicant:", page_number=1)
DOB = TextFormField(name="text_2", label="Date of birth", max_length=10)
ADDRESS = TextFormField(name="address", label="Address", multiline=True)
AGREE = CheckboxFormField(name="agree", label="I agree", on_value="On", current_value="Off")
Q3 = ChoiceFormField(
    name="q3",
    type="radio",
    label="Question 3",
    options=[FieldOption(value="0", label="Yes"), FieldOption(value="1", label="No")],
)
COUNTRY = ChoiceFormField(
    name="country",
    type="combobox",
    options=[FieldOption(value="FR", label="France"), FieldOption(value="DE", label="Germany")],
)
LANGS = ChoiceFormField(
    name="langs",
    type="listbox",
    multi_select=True,
    options=[
        FieldOption(value="en", label="English"),
        FieldOption(value="fr", label="French"),
        FieldOption(value="de", label="German"),
    ],
)
FIELDS: list[FillableFormField] = [NAME, DOB, ADDRESS, AGREE, Q3, COUNTRY, LANGS]


def _validate(*assignments: tuple[str, ModelValue]) -> tuple[dict[str, str], list[RejectedFieldValue]]:
    output = _FormFillOutput(assignments=[_FieldAssignment(field_name=n, value=v) for n, v in assignments])
    response = validate_assignments(output, FIELDS)
    return {f.field_name: f.value for f in response.filled}, response.rejected


def test_whole_number_answers_are_not_turned_into_decimals() -> None:
    filled, _ = _validate(("text_1", 5550100123))
    assert filled == {"text_1": "5550100123"}


def test_text_value_is_kept_and_single_line_whitespace_collapsed() -> None:
    filled, rejected = _validate(("text_1", "  Jane \n Doe "))
    assert filled == {"text_1": "Jane Doe"}
    assert rejected == []


def test_multiline_text_keeps_line_breaks_and_joins_lists() -> None:
    filled, _ = _validate(("address", ["1 Main St", "Springfield"]))
    assert filled == {"address": "1 Main St\nSpringfield"}


def test_text_over_max_length_is_rejected_not_truncated() -> None:
    filled, rejected = _validate(("text_2", "2 April 1990"))
    assert filled == {}
    assert rejected == [RejectedFieldValue(field_name="text_2", value="2 April 1990", reason=RejectionReason.TOO_LONG)]


@pytest.mark.parametrize("answer", ["checked", "Yes", "TRUE", "x", True, 1, "on"])
def test_checkbox_truthy_answers_map_to_the_on_state(answer: str | bool | int) -> None:
    filled, _ = _validate(("agree", answer))
    assert filled == {"agree": "On"}


@pytest.mark.parametrize("answer", ["unchecked", "no", False, "Off", 0])
def test_checkbox_falsy_answers_map_to_off(answer: str | bool | int) -> None:
    filled, _ = _validate(("agree", answer))
    assert filled == {"agree": "Off"}


def test_checkbox_nonsense_is_rejected() -> None:
    filled, rejected = _validate(("agree", "maybe"))
    assert filled == {}
    assert rejected[0].reason is RejectionReason.NOT_A_CHECKBOX_STATE


def test_radio_label_maps_to_stored_value_case_insensitively() -> None:
    filled, _ = _validate(("q3", "yes"))
    assert filled == {"q3": "0"}


def test_radio_stored_value_is_not_accepted_as_an_answer() -> None:
    # "1" is the widget index of "No"; the model only ever sees labels, so a bare
    # number is not a choice and must not silently select the second option.
    filled, rejected = _validate(("q3", "1"))
    assert filled == {}
    assert rejected[0].reason is RejectionReason.NOT_AN_OPTION


def test_dropdown_value_outside_options_is_rejected() -> None:
    filled, rejected = _validate(("country", "Spain"))
    assert filled == {}
    assert rejected == [RejectedFieldValue(field_name="country", value="Spain", reason=RejectionReason.NOT_AN_OPTION)]


def test_single_choice_with_several_values_is_rejected() -> None:
    _, rejected = _validate(("country", ["France", "Germany"]))
    assert rejected[0].reason is RejectionReason.MULTIPLE_VALUES


@pytest.mark.parametrize("answer", [["English", "german"], "English, German", "English;German"])
def test_multi_select_accepts_lists_and_separated_strings(answer: str | list[str]) -> None:
    filled, _ = _validate(("langs", answer))
    assert filled == {"langs": "en,de"}


def test_multi_select_with_one_unknown_choice_is_rejected_whole() -> None:
    filled, rejected = _validate(("langs", ["English", "Klingon"]))
    assert filled == {}
    assert rejected[0].reason is RejectionReason.NOT_AN_OPTION


def test_unknown_field_is_reported_and_valid_ones_still_apply() -> None:
    filled, rejected = _validate(("first_name", "Jane"), ("text_1", "Jane Doe"))
    assert filled == {"text_1": "Jane Doe"}
    assert rejected == [RejectedFieldValue(field_name="first_name", value="Jane", reason=RejectionReason.UNKNOWN_FIELD)]


def test_field_name_matches_loosely_when_unambiguous() -> None:
    filled, _ = _validate(('"TEXT_1"', "Jane Doe"))
    assert filled == {"text_1": "Jane Doe"}


def test_loose_name_match_is_refused_when_ambiguous() -> None:
    fields: list[FillableFormField] = [TextFormField(name="Name"), TextFormField(name="name ")]
    output = _FormFillOutput(assignments=[_FieldAssignment(field_name="NAME", value="Jane")])
    response = validate_assignments(output, fields)
    assert response.filled == []
    assert response.rejected[0].reason is RejectionReason.UNKNOWN_FIELD


def test_first_valid_value_wins_and_repeats_are_reported() -> None:
    filled, rejected = _validate(("text_1", "Jane Doe"), ("text_1", "John Doe"))
    assert filled == {"text_1": "Jane Doe"}
    assert rejected == [RejectedFieldValue(field_name="text_1", value="John Doe", reason=RejectionReason.DUPLICATE)]


def test_invalid_first_value_does_not_block_a_later_valid_one() -> None:
    filled, rejected = _validate(("country", "Spain"), ("country", "France"))
    assert filled == {"country": "FR"}
    assert [r.reason for r in rejected] == [RejectionReason.NOT_AN_OPTION]


def test_blank_values_count_as_leaving_the_field_alone() -> None:
    filled, rejected = _validate(("text_1", "  "), ("langs", []))
    assert filled == {}
    assert rejected == []


def test_unused_details_are_trimmed_and_blanks_dropped() -> None:
    output = _FormFillOutput(unused_details=[" phone 555-0100 ", ""])
    assert validate_assignments(output, FIELDS).unused_details == ["phone 555-0100"]


def test_rendered_field_shows_labels_never_stored_values() -> None:
    line = json.loads(render_field(Q3.model_copy(update={"current_value": "1"})))
    assert line == {
        "name": "q3",
        "type": "radio",
        "label": "Question 3",
        "choices": ["Yes", "No"],
        "currentValue": "No",
    }


def test_rendered_checkbox_shows_its_state_in_words() -> None:
    assert json.loads(render_field(AGREE))["currentValue"] == "unchecked"


def test_prompt_contains_instructions_and_every_field() -> None:
    prompt = build_prompt(FormFillRequest(instructions="Name Jane Doe", fields=FIELDS))
    assert "Name Jane Doe" in prompt
    assert all(f'"name": "{field.name}"' in prompt for field in FIELDS)
    assert "Name of applicant:" in prompt


def test_choice_field_requires_options() -> None:
    with pytest.raises(ValidationError):
        ChoiceFormField(name="q", type="radio", options=[])


def test_request_rejects_unfillable_field_types() -> None:
    with pytest.raises(ValidationError):
        FormFillRequest.model_validate(
            {"instructions": "x", "fields": [{"name": "sig", "type": "signature", "currentValue": ""}]}
        )


@pytest.mark.anyio
async def test_agent_validates_the_model_answer(runtime: AppRuntime) -> None:
    agent = FormFillAgent(runtime)
    answer = _FormFillOutput(
        assignments=[
            _FieldAssignment(field_name="text_1", value="Jane Doe"),
            _FieldAssignment(field_name="q3", value="Maybe"),
        ],
        unused_details=["born 02/04/1990"],
    )
    run = AsyncMock(return_value=SimpleNamespace(output=answer))
    agent._agent.run = run

    response = await agent.fill(FormFillRequest(instructions="Name Jane Doe", fields=FIELDS))

    assert response.filled == [FilledFieldValue(field_name="text_1", value="Jane Doe")]
    assert [r.reason for r in response.rejected] == [RejectionReason.NOT_AN_OPTION]
    assert response.unused_details == ["born 02/04/1990"]
    assert run.await_args is not None
    assert "Name Jane Doe" in run.await_args.args[0]


def _runtime_answering(app_settings: AppSettings, text: str) -> AppRuntime:
    def respond(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(text)])

    return build_runtime(app_settings, smart_model=FunctionModel(respond))


@pytest.mark.anyio
async def test_parseable_answer_with_bad_entries_is_salvaged(app_settings: AppSettings) -> None:
    text = json.dumps(
        {
            "assignments": [
                {"fieldName": "text_1", "value": "Jane Doe"},
                {"fieldName": "agree", "value": True},
                {"fieldName": "made_up", "value": "x"},
                {"fieldName": "country", "value": "Atlantis"},
            ]
        }
    )
    agent = FormFillAgent(_runtime_answering(app_settings, text))

    response = await agent.fill(FormFillRequest(instructions="Jane Doe, I agree", fields=FIELDS))

    assert {f.field_name: f.value for f in response.filled} == {"text_1": "Jane Doe", "agree": "On"}
    assert [(r.field_name, r.reason) for r in response.rejected] == [
        ("made_up", RejectionReason.UNKNOWN_FIELD),
        ("country", RejectionReason.NOT_AN_OPTION),
    ]


@pytest.mark.anyio
async def test_malformed_model_output_raises_after_retries(app_settings: AppSettings) -> None:
    agent = FormFillAgent(_runtime_answering(app_settings, '{"assignments": [{"fieldName": "text_1", '))

    with pytest.raises(UnexpectedModelBehavior):
        await agent.fill(FormFillRequest(instructions="Name Jane Doe", fields=FIELDS))
