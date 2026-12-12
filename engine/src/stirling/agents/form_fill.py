"""Proposes form field values from free-text instructions; Python decides which survive.

The model output is deliberately loose (any field name, any scalar or list value)
so a small local model can still produce something parseable. ``validate_assignments``
then holds every proposal to the fields the caller sent: unknown names, values that
are not one of a field's choices, and over-long text are reported, never applied.
"""

from __future__ import annotations

import json
import logging
import re

from pydantic import Field
from pydantic_ai import Agent

from stirling.agents.output_mode import output_retries, structured_output
from stirling.contracts.form_fill import (
    CheckboxFormField,
    ChoiceFormField,
    FillableFormField,
    FilledFieldValue,
    FormFillRequest,
    FormFillResponse,
    RejectedFieldValue,
    RejectionReason,
    TextFormField,
)
from stirling.models import ApiModel
from stirling.services import AppRuntime

logger = logging.getLogger(__name__)

CHECKBOX_OFF = "Off"
_TRUTHY = frozenset({"yes", "y", "true", "on", "checked", "ticked", "selected", "x", "1"})
_FALSY = frozenset({"no", "n", "false", "off", "unchecked", "unticked", "unselected", "0"})
_LIST_SEPARATOR = re.compile(r"\s*[,;]\s*")

# Small models answer a checkbox with true, a count with 3 or an address with a list.
type ModelValue = str | bool | float | list[str]

_SYSTEM_PROMPT = """\
You fill in a PDF form for the user. You get the user's instructions and the form's \
fields, one JSON object per line.

Rules:
- Only fill a field when the instructions clearly give its value. Never guess or invent data.
- Use each field's "name" exactly as written.
- Work out what a field is from its "label", "tooltip" and "nearbyText".
- checkbox: answer "checked" or "unchecked".
- radio, combobox, listbox: answer exactly one of the field's "choices". When the field \
says "multiSelect": true you may answer several choices as a list.
- text: answer the text to type. Keep the user's spelling and date format unless the \
field's label asks for another format.
- Put any detail from the instructions that fits no field in unused_details.
"""


class _FieldAssignment(ApiModel):
    field_name: str = Field(description="The field's name, exactly as listed.")
    value: ModelValue = Field(description="The value to put in the field.")


class _FormFillOutput(ApiModel):
    """Raw model answer, before it is checked against the form's fields."""

    assignments: list[_FieldAssignment] = Field(default_factory=list)
    unused_details: list[str] = Field(
        default_factory=list,
        description="Details from the instructions that fit no field.",
    )


def _normalise_name(name: str) -> str:
    return " ".join(name.strip().strip("\"'`").split()).casefold()


def _resolve_field(name: str, fields_by_name: dict[str, FillableFormField]) -> FillableFormField | None:
    """Exact name first, then a unique case- and whitespace-insensitive match.

    Small models routinely change the case of a name or drop quotes around it;
    an ambiguous loose match is treated as unknown rather than guessed.
    """
    if name in fields_by_name:
        return fields_by_name[name]
    target = _normalise_name(name)
    matches = [field for key, field in fields_by_name.items() if _normalise_name(key) == target]
    return matches[0] if len(matches) == 1 else None


def _as_items(value: ModelValue) -> list[str]:
    if isinstance(value, list):
        return [item.strip() for item in value if item.strip()]
    if isinstance(value, bool):
        return ["true" if value else "false"]
    if isinstance(value, float) and value.is_integer():
        return [str(int(value))]
    return [str(value).strip()]


def _raw_text(value: ModelValue) -> str:
    return ", ".join(_as_items(value)) if isinstance(value, list) else _as_items(value)[0]


def _checkbox_value(field: CheckboxFormField, items: list[str]) -> str | RejectionReason:
    if len(items) != 1:
        return RejectionReason.MULTIPLE_VALUES
    answer = items[0].casefold()
    if answer in _TRUTHY or answer == field.on_value.casefold():
        return field.on_value
    if answer in _FALSY:
        return CHECKBOX_OFF
    return RejectionReason.NOT_A_CHECKBOX_STATE


def _choice_value(field: ChoiceFormField, items: list[str]) -> str | RejectionReason:
    value_by_label = {option.label.casefold(): option.value for option in field.options}
    if len(items) == 1 and items[0].casefold() not in value_by_label and field.multi_select:
        items = [item for item in _LIST_SEPARATOR.split(items[0]) if item]
    if not field.multi_select and len(items) > 1:
        return RejectionReason.MULTIPLE_VALUES
    chosen: list[str] = []
    for item in items:
        value = value_by_label.get(item.casefold())
        if value is None:
            return RejectionReason.NOT_AN_OPTION
        if value not in chosen:
            chosen.append(value)
    return ",".join(chosen)


def _text_value(field: TextFormField, value: ModelValue) -> str | RejectionReason:
    text = "\n".join(value) if isinstance(value, list) else _raw_text(value)
    if not field.multiline:
        text = " ".join(text.split())
    if field.max_length is not None and len(text) > field.max_length:
        return RejectionReason.TOO_LONG
    return text


def _coerce(field: FillableFormField, value: ModelValue) -> str | RejectionReason:
    match field:
        case CheckboxFormField():
            return _checkbox_value(field, _as_items(value))
        case ChoiceFormField():
            return _choice_value(field, _as_items(value))
        case TextFormField():
            return _text_value(field, value)


def _is_blank(value: ModelValue) -> bool:
    return not isinstance(value, bool) and not any(_as_items(value))


def validate_assignments(output: _FormFillOutput, fields: list[FillableFormField]) -> FormFillResponse:
    """Hold the model's proposals to the request's fields and their allowed values.

    Each surviving value is converted to the form's stored encoding (a checkbox's
    on-state or ``"Off"``, an option's value rather than its label). A blank
    proposal counts as leaving the field alone. When a field is proposed twice the
    first valid value stands and later ones are reported as duplicates.
    """
    fields_by_name = {field.name: field for field in fields}
    filled: dict[str, FilledFieldValue] = {}
    rejected: list[RejectedFieldValue] = []

    for assignment in output.assignments:
        if _is_blank(assignment.value):
            continue
        raw = _raw_text(assignment.value)
        field = _resolve_field(assignment.field_name, fields_by_name)
        if field is None:
            rejected.append(
                RejectedFieldValue(field_name=assignment.field_name, value=raw, reason=RejectionReason.UNKNOWN_FIELD)
            )
            continue
        if field.name in filled:
            rejected.append(RejectedFieldValue(field_name=field.name, value=raw, reason=RejectionReason.DUPLICATE))
            continue
        coerced = _coerce(field, assignment.value)
        if isinstance(coerced, RejectionReason):
            rejected.append(RejectedFieldValue(field_name=field.name, value=raw, reason=coerced))
        else:
            filled[field.name] = FilledFieldValue(field_name=field.name, value=coerced)

    unused = [detail.strip() for detail in output.unused_details if detail.strip()]
    return FormFillResponse(filled=list(filled.values()), rejected=rejected, unused_details=unused)


def _current_display(field: FillableFormField) -> str:
    match field:
        case CheckboxFormField():
            return "checked" if field.current_value == field.on_value else "unchecked"
        case ChoiceFormField():
            label_by_value = {option.value: option.label for option in field.options}
            current = field.current_value.split(",") if field.multi_select else [field.current_value]
            return ", ".join(label_by_value[value] for value in current if value in label_by_value)
        case TextFormField():
            return field.current_value


def render_field(field: FillableFormField) -> str:
    """One JSON line per field: quoting keeps odd names unambiguous for the model."""
    entry: dict[str, object] = {"name": field.name, "type": field.type}
    for key, text in (("label", field.label), ("tooltip", field.tooltip), ("nearbyText", field.nearby_text)):
        if text:
            entry[key] = text
    if field.page_number is not None:
        entry["page"] = field.page_number
    if isinstance(field, ChoiceFormField):
        entry["choices"] = [option.label for option in field.options]
        if field.multi_select:
            entry["multiSelect"] = True
    if isinstance(field, TextFormField) and field.multiline:
        entry["multiline"] = True
    current = _current_display(field)
    if current:
        entry["currentValue"] = current
    return json.dumps(entry, ensure_ascii=False)


def build_prompt(request: FormFillRequest) -> str:
    fields = "\n".join(render_field(field) for field in request.fields)
    return f"User instructions:\n{request.instructions}\n\nForm fields:\n{fields}"


class FormFillAgent:
    """Proposes values for a form's fields from the user's instructions.

    One smart-model pass, then ``validate_assignments``. Nothing is written to a PDF:
    the caller applies the result to a draft the user reviews and saves. Raises
    ``pydantic_ai.exceptions.UnexpectedModelBehavior`` when the model's output stays
    unparseable after the provider's output retries.
    """

    def __init__(self, runtime: AppRuntime) -> None:
        provider = runtime.settings.chat_provider
        self._agent = Agent(
            model=runtime.smart_model,
            output_type=structured_output([_FormFillOutput], chat_provider=provider),
            retries=output_retries(provider),
            system_prompt=_SYSTEM_PROMPT,
            model_settings=runtime.smart_model_settings,
        )

    async def fill(self, request: FormFillRequest) -> FormFillResponse:
        result = await self._agent.run(build_prompt(request))
        response = validate_assignments(result.output, request.fields)
        logger.info(
            "[form-fill] fields=%d filled=%d rejected=%d unused=%d",
            len(request.fields),
            len(response.filled),
            len(response.rejected),
            len(response.unused_details),
        )
        return response
