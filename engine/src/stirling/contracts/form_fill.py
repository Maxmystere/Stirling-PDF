from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from stirling.models import ApiModel

MAX_FORM_FILL_FIELDS = 1000
MAX_INSTRUCTIONS_CHARS = 4000
MAX_FIELD_TEXT_CHARS = 500
MAX_VALUE_CHARS = 2000


class FieldOption(ApiModel):
    """One choice of a radio, dropdown or list field.

    ``value`` is what the form stores when this choice is picked and is never shown
    to the model, which picks by ``label``. They differ for radios, whose stored
    value is the widget index.
    """

    value: str = Field(max_length=MAX_VALUE_CHARS)
    label: str = Field(min_length=1, max_length=MAX_FIELD_TEXT_CHARS)


class _FillableFieldBase(ApiModel):
    name: str = Field(min_length=1, max_length=MAX_FIELD_TEXT_CHARS)
    label: str | None = Field(default=None, max_length=MAX_FIELD_TEXT_CHARS)
    tooltip: str | None = Field(default=None, max_length=MAX_FIELD_TEXT_CHARS)
    page_number: int | None = Field(default=None, ge=1)
    nearby_text: str | None = Field(
        default=None,
        max_length=MAX_FIELD_TEXT_CHARS,
        description="Text printed next to or above the field on the page.",
    )
    current_value: str = Field(default="", max_length=MAX_VALUE_CHARS)


class TextFormField(_FillableFieldBase):
    type: Literal["text"] = "text"
    multiline: bool = False
    max_length: int | None = Field(default=None, ge=1)


class CheckboxFormField(_FillableFieldBase):
    """``current_value`` is ``on_value`` when ticked and ``"Off"`` otherwise."""

    type: Literal["checkbox"] = "checkbox"
    on_value: str = Field(min_length=1, max_length=MAX_VALUE_CHARS)


class ChoiceFormField(_FillableFieldBase):
    """``current_value`` is an option value, or a comma-joined list of them when ``multi_select``."""

    type: Literal["radio", "combobox", "listbox"]
    options: list[FieldOption] = Field(min_length=1)
    multi_select: bool = False


FillableFormField = Annotated[
    TextFormField | CheckboxFormField | ChoiceFormField,
    Field(discriminator="type"),
]


class FormFillRequest(ApiModel):
    """Fill a form's editable fields from the user's free-text instructions.

    Only fields the user may edit belong here: read-only, button and signature
    fields are the caller's to leave out.
    """

    instructions: str = Field(min_length=1, max_length=MAX_INSTRUCTIONS_CHARS)
    fields: list[FillableFormField] = Field(min_length=1, max_length=MAX_FORM_FILL_FIELDS)


class FilledFieldValue(ApiModel):
    """``value`` is already in the form's stored encoding, ready to set as-is."""

    field_name: str
    value: str


class RejectionReason(StrEnum):
    UNKNOWN_FIELD = "unknownField"
    NOT_AN_OPTION = "notAnOption"
    NOT_A_CHECKBOX_STATE = "notACheckboxState"
    TOO_LONG = "tooLong"
    MULTIPLE_VALUES = "multipleValues"
    DUPLICATE = "duplicate"


class RejectedFieldValue(ApiModel):
    """A value the model proposed that failed validation; ``value`` is the model's raw text."""

    field_name: str
    value: str
    reason: RejectionReason


class FormFillResponse(ApiModel):
    """Validated proposal; nothing here has been written to the PDF.

    ``filled`` holds at most one entry per field. Fields absent from both lists
    were left alone by the model. ``unused_details`` are parts of the
    instructions the model could not place in any field, in its own words.
    """

    filled: list[FilledFieldValue] = Field(default_factory=list)
    rejected: list[RejectedFieldValue] = Field(default_factory=list)
    unused_details: list[str] = Field(default_factory=list)
