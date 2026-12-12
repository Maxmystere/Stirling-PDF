/**
 * Translates the Fill draft's fields into the AI engine's FormFillRequest and
 * reads its proposal back. The value encodings here must match FieldInput,
 * because applied values go straight into the draft: a checkbox is its on-state
 * or "Off", a radio is the widget index, a multi-select is comma-joined.
 */
import apiClient from "@editor/services/apiClient";
import type { FormField } from "@editor/tools/formFill/types";

export const MAX_AI_FIELDS = 1000;
const MAX_TEXT = 500;
const MAX_VALUE = 2000;

interface FieldOption {
  value: string;
  label: string;
}

interface FieldBase {
  name: string;
  label: string | null;
  tooltip: string | null;
  pageNumber: number | null;
  currentValue: string;
}

export type AiFillableField =
  | (FieldBase & { type: "text"; multiline: boolean; maxLength: number | null })
  | (FieldBase & { type: "checkbox"; onValue: string })
  | (FieldBase & {
      type: "radio" | "combobox" | "listbox";
      options: FieldOption[];
      multiSelect: boolean;
    });

export interface AiFormFillRequest {
  instructions: string;
  fields: AiFillableField[];
}

export type RejectionReason =
  | "unknownField"
  | "notAnOption"
  | "notACheckboxState"
  | "tooLong"
  | "multipleValues"
  | "duplicate";

export interface AiFormFillProposal {
  filled: { fieldName: string; value: string }[];
  rejected: { fieldName: string; value: string; reason: RejectionReason }[];
  unusedDetails: string[];
}

export interface AiFillReport {
  filled: string[];
  skipped: string[];
  rejected: AiFormFillProposal["rejected"];
  unusedDetails: string[];
}

const clip = (text: string | null | undefined, max: number): string | null =>
  text ? text.slice(0, max) : null;

function radioOptions(field: FormField): FieldOption[] {
  return (field.widgets ?? []).map((widget, i) => ({
    value: String(i),
    label: (field.options?.[i] || widget.exportValue || String(i)).slice(
      0,
      MAX_TEXT,
    ),
  }));
}

function choiceOptions(field: FormField): FieldOption[] {
  return (field.options ?? []).map((value, i) => ({
    value: value.slice(0, MAX_VALUE),
    label: (field.displayOptions?.[i] || value).slice(0, MAX_TEXT),
  }));
}

/** Null for fields the user cannot fill here: read-only, buttons, signatures, choices without options. */
export function toAiField(
  field: FormField,
  currentValue: string,
): AiFillableField | null {
  if (field.readOnly) return null;
  const pageIndex = field.widgets?.[0]?.pageIndex;
  const base: FieldBase = {
    name: field.name,
    label: clip(field.label, MAX_TEXT),
    tooltip: clip(field.tooltip, MAX_TEXT),
    pageNumber: pageIndex === undefined ? null : pageIndex + 1,
    currentValue: currentValue.slice(0, MAX_VALUE),
  };
  switch (field.type) {
    case "text":
      return {
        ...base,
        type: "text",
        multiline: field.multiline,
        maxLength:
          field.maxLength && field.maxLength > 0 ? field.maxLength : null,
      };
    case "checkbox":
      return {
        ...base,
        type: "checkbox",
        onValue: field.widgets?.[0]?.exportValue || "Yes",
      };
    case "radio": {
      const options = radioOptions(field);
      return options.length
        ? { ...base, type: "radio", options, multiSelect: false }
        : null;
    }
    case "combobox":
    case "listbox": {
      const options = choiceOptions(field);
      return options.length
        ? {
            ...base,
            type: field.type,
            options,
            multiSelect: field.type === "listbox" && field.multiSelect,
          }
        : null;
    }
    default:
      return null;
  }
}

export function buildAiFormFillRequest(
  fields: FormField[],
  getValue: (name: string) => string,
  instructions: string,
): AiFormFillRequest {
  return {
    instructions: instructions.trim(),
    fields: fields.flatMap((field) => {
      const aiField = toAiField(field, getValue(field.name));
      return aiField ? [aiField] : [];
    }),
  };
}

/**
 * Values safe to put in the draft. Only fields that were sent are accepted,
 * whatever the server returns, so a misbehaving proxy cannot write to a
 * read-only or unknown field.
 */
export function applicableValues(
  request: AiFormFillRequest,
  proposal: AiFormFillProposal,
): Map<string, string> {
  const sent = new Set(request.fields.map((field) => field.name));
  const values = new Map<string, string>();
  for (const { fieldName, value } of proposal.filled) {
    if (sent.has(fieldName) && !values.has(fieldName))
      values.set(fieldName, value);
  }
  return values;
}

export function buildReport(
  request: AiFormFillRequest,
  applied: Map<string, string>,
  proposal: AiFormFillProposal,
): AiFillReport {
  const rejectedNames = new Set(proposal.rejected.map((r) => r.fieldName));
  return {
    filled: [...applied.keys()],
    skipped: request.fields
      .map((field) => field.name)
      .filter((name) => !applied.has(name) && !rejectedNames.has(name)),
    rejected: proposal.rejected,
    unusedDetails: proposal.unusedDetails,
  };
}

/** Reads the PDF on the server to find the text around each field; never modifies it. */
export async function requestAiFormFill(
  file: File | Blob,
  request: AiFormFillRequest,
): Promise<AiFormFillProposal> {
  const formData = new FormData();
  formData.append("fileInput", file);
  formData.append("request", JSON.stringify(request));
  const response = await apiClient.post<AiFormFillProposal>(
    "/api/v1/ai/tools/form-fill",
    formData,
    { suppressErrorToast: true },
  );
  return response.data;
}
