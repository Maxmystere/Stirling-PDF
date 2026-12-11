import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MantineProvider } from "@mantine/core";
import type { FormField } from "@editor/tools/formFill/types";
import type { AiFormFillProposal } from "@editor/tools/formFill/formFillAi";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, def?: string | Record<string, unknown>) => {
      const template = typeof def === "string" ? def : def?.defaultValue;
      const vars = typeof def === "object" ? def : {};
      return typeof template === "string"
        ? template.replace(/\{\{(\w+)\}\}/g, (_m, k) => String(vars[k] ?? ""))
        : key;
    },
  }),
}));

const formFill = vi.hoisted(() => ({
  fields: [] as FormField[],
  setValue: vi.fn(),
  submitForm: vi.fn(),
}));
vi.mock("@editor/tools/formFill/FormFillContext", () => ({
  useFormFill: () => ({
    state: { fields: formFill.fields },
    forFileId: "file-1",
    getValue: () => "",
    setValue: formFill.setValue,
    submitForm: formFill.submitForm,
  }),
}));

const enabled = vi.hoisted(() => ({ value: true }));
vi.mock("@editor/hooks/useAiFormFillEnabled", () => ({
  useAiFormFillEnabled: () => enabled.value,
}));

const requestAiFormFill = vi.hoisted(() => vi.fn());
vi.mock("@editor/tools/formFill/formFillAi", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  requestAiFormFill,
}));

import { FormFillAiAssist } from "@editor/tools/formFill/FormFillAiAssist";

function textField(name: string, label: string): FormField {
  return {
    name,
    label,
    type: "text",
    value: "",
    options: null,
    displayOptions: null,
    required: false,
    readOnly: false,
    multiSelect: false,
    multiline: false,
    tooltip: null,
    widgets: [{ pageIndex: 0, x: 0, y: 0, width: 10, height: 10 }],
  };
}

function renderAssist() {
  return render(
    <MantineProvider>
      <FormFillAiAssist file={new Blob(["%PDF"])} onShowField={vi.fn()} />
    </MantineProvider>,
  );
}

async function fillWithAi(instructions: string) {
  fireEvent.click(screen.getAllByRole("button", { name: "Fill with AI" })[0]);
  fireEvent.change(screen.getByLabelText("Your details or instructions"), {
    target: { value: instructions },
  });
  fireEvent.click(screen.getAllByRole("button", { name: "Fill with AI" })[1]);
  await waitFor(() => expect(requestAiFormFill).toHaveBeenCalled());
}

describe("FormFillAiAssist", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    enabled.value = true;
    formFill.fields = [
      textField("text_1", "Full name"),
      textField("text_2", "Email"),
    ];
  });

  it("renders nothing while Fill with AI is switched off", () => {
    enabled.value = false;
    renderAssist();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("puts proposed values in the draft and never saves the PDF", async () => {
    const proposal: AiFormFillProposal = {
      filled: [{ fieldName: "text_1", value: "Jane Doe" }],
      rejected: [{ fieldName: "ghost", value: "x", reason: "unknownField" }],
      unusedDetails: ["born 02/04/1990"],
    };
    requestAiFormFill.mockResolvedValue(proposal);
    renderAssist();

    await fillWithAi("Name Jane Doe, born 02/04/1990");

    await waitFor(() =>
      expect(formFill.setValue).toHaveBeenCalledWith("text_1", "Jane Doe"),
    );
    expect(formFill.setValue).toHaveBeenCalledTimes(1);
    expect(formFill.submitForm).not.toHaveBeenCalled();
    expect(requestAiFormFill.mock.calls[0][1]).toMatchObject({
      instructions: "Name Jane Doe, born 02/04/1990",
      fields: [{ name: "text_1" }, { name: "text_2" }],
    });
    expect(await screen.findByText("Filled 1 fields")).toBeTruthy();
    expect(screen.getByText("born 02/04/1990")).toBeTruthy();
    expect(screen.getByText(/ghost/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Email" })).toBeTruthy();
  });

  it("shows an error and changes nothing when the AI answer is unreadable", async () => {
    requestAiFormFill.mockRejectedValue(
      Object.assign(new Error("Bad Gateway"), {
        isAxiosError: true,
        response: { status: 502 },
      }),
    );
    renderAssist();

    await fillWithAi("Name Jane Doe");

    expect(
      await screen.findByText(/The AI's answer could not be read/),
    ).toBeTruthy();
    expect(formFill.setValue).not.toHaveBeenCalled();
  });
});
