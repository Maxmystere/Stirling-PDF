import { describe, expect, it } from "vitest";
import type {
  FormField,
  WidgetCoordinates,
} from "@editor/tools/formFill/types";
import {
  applicableValues,
  buildAiFormFillRequest,
  buildReport,
  toAiField,
  type AiFormFillProposal,
} from "@editor/tools/formFill/formFillAi";

function widget(pageIndex: number, exportValue?: string): WidgetCoordinates {
  return { pageIndex, x: 0, y: 0, width: 10, height: 10, exportValue };
}

function field(overrides: Partial<FormField>): FormField {
  return {
    name: "f",
    label: "",
    type: "text",
    value: "",
    options: null,
    displayOptions: null,
    required: false,
    readOnly: false,
    multiSelect: false,
    multiline: false,
    tooltip: null,
    widgets: [widget(0)],
    ...overrides,
  };
}

describe("toAiField", () => {
  it("encodes a radio choice as the widget index FieldInput stores", () => {
    const radio = field({
      name: "q3",
      type: "radio",
      options: ["Yes", "No"],
      widgets: [widget(1, "Choice1"), widget(1, "Choice2")],
    });
    expect(toAiField(radio, "1")).toMatchObject({
      type: "radio",
      pageNumber: 2,
      currentValue: "1",
      options: [
        { value: "0", label: "Yes" },
        { value: "1", label: "No" },
      ],
    });
  });

  it("labels an unnamed radio option the way FieldInput shows it", () => {
    const radio = field({ type: "radio", widgets: [widget(0), widget(0)] });
    expect(toAiField(radio, "")).toMatchObject({
      options: [
        { value: "0", label: "0" },
        { value: "1", label: "1" },
      ],
    });
  });

  it("uses the checkbox export value as its on-state, defaulting to Yes", () => {
    expect(
      toAiField(field({ type: "checkbox", widgets: [widget(0, "On")] }), "Off"),
    ).toMatchObject({ type: "checkbox", onValue: "On" });
    expect(toAiField(field({ type: "checkbox" }), "Off")).toMatchObject({
      onValue: "Yes",
    });
  });

  it("pairs dropdown values with their display labels", () => {
    const combo = field({
      type: "combobox",
      options: ["FR", "DE"],
      displayOptions: ["France", "Germany"],
    });
    expect(toAiField(combo, "")).toMatchObject({
      options: [
        { value: "FR", label: "France" },
        { value: "DE", label: "Germany" },
      ],
      multiSelect: false,
    });
  });

  it("leaves out fields the user cannot fill", () => {
    expect(toAiField(field({ readOnly: true }), "")).toBeNull();
    expect(toAiField(field({ type: "button" }), "")).toBeNull();
    expect(toAiField(field({ type: "signature" }), "")).toBeNull();
    expect(toAiField(field({ type: "listbox", options: [] }), "")).toBeNull();
  });

  it("drops a non-positive max length rather than sending a bad limit", () => {
    expect(toAiField(field({ maxLength: 0 }), "")).toMatchObject({
      maxLength: null,
    });
  });
});

describe("applying a proposal", () => {
  const fields = [
    field({ name: "name" }),
    field({ name: "email" }),
    field({ name: "locked", readOnly: true }),
    field({
      name: "q3",
      type: "radio",
      options: ["Yes", "No"],
      widgets: [widget(0), widget(0)],
    }),
  ];
  const request = buildAiFormFillRequest(fields, () => "", "  Jane Doe  ");

  it("sends only fillable fields and trims the instructions", () => {
    expect(request.instructions).toBe("Jane Doe");
    expect(request.fields.map((f) => f.name)).toEqual(["name", "email", "q3"]);
  });

  it("never applies a value to a field that was not sent", () => {
    const proposal: AiFormFillProposal = {
      filled: [
        { fieldName: "name", value: "Jane Doe" },
        { fieldName: "locked", value: "x" },
        { fieldName: "ghost", value: "x" },
        { fieldName: "name", value: "John" },
      ],
      rejected: [],
      unusedDetails: [],
    };
    expect([...applicableValues(request, proposal)]).toEqual([
      ["name", "Jane Doe"],
    ]);
  });

  it("reports filled, rejected, unplaced and untouched fields", () => {
    const proposal: AiFormFillProposal = {
      filled: [{ fieldName: "name", value: "Jane Doe" }],
      rejected: [{ fieldName: "q3", value: "Maybe", reason: "notAnOption" }],
      unusedDetails: ["born 02/04/1990"],
    };
    const report = buildReport(
      request,
      applicableValues(request, proposal),
      proposal,
    );
    expect(report).toEqual({
      filled: ["name"],
      skipped: ["email"],
      rejected: [{ fieldName: "q3", value: "Maybe", reason: "notAnOption" }],
      unusedDetails: ["born 02/04/1990"],
    });
  });
});
