import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { isAxiosError } from "axios";
import { Stack, Text, Textarea } from "@mantine/core";
import { type FormFillAiAssistProps } from "@editor-core/tools/formFill/FormFillAiAssist";
import { Banner } from "@editor/ui/Banner";
import { Button } from "@editor/ui/Button";
import { Collapsible } from "@editor/ui/Collapsible";
import { Icon } from "@editor/ui/Icon";
import { useFormFill } from "@editor/tools/formFill/FormFillContext";
import { useAiFormFillEnabled } from "@editor/hooks/useAiFormFillEnabled";
import { privateContentClassName } from "@editor/components/shared/privateContentClassName";
import {
  MAX_AI_FIELDS,
  applicableValues,
  buildAiFormFillRequest,
  buildReport,
  requestAiFormFill,
  type AiFillReport,
} from "@editor/tools/formFill/formFillAi";

export { type FormFillAiAssistProps };

function failureMessage(err: unknown, t: TFunction): string {
  switch (isAxiosError(err) ? err.response?.status : undefined) {
    case 502:
      return t(
        "formFill.ai.modelOutputUnreadable",
        "The AI's answer could not be read. Try again, or shorten your instructions.",
      );
    case 503:
      return t(
        "formFill.ai.unavailable",
        "Fill with AI is turned off, or the AI engine cannot be reached.",
      );
    case 504:
      return t(
        "formFill.ai.timedOut",
        "The AI took too long to answer. Try again with fewer details.",
      );
    default:
      return t("formFill.ai.error", "Fill with AI failed. Try again.");
  }
}

/**
 * Puts AI-proposed values into the Fill draft through the same setValue a user's
 * typing goes through, so they stay unsaved until the user clicks Save.
 */
export function FormFillAiAssist({ file, onShowField }: FormFillAiAssistProps) {
  const enabled = useAiFormFillEnabled();
  const { t } = useTranslation();
  const { state, forFileId, getValue, setValue } = useFormFill();
  const [open, setOpen] = useState(false);
  const [instructions, setInstructions] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [report, setReport] = useState<AiFillReport | null>(null);

  // A reply that lands after the user switched documents belongs to the old draft.
  const fileIdRef = useRef(forFileId);
  useEffect(() => {
    fileIdRef.current = forFileId;
    setReport(null);
    setError(null);
  }, [forFileId]);

  const fieldsByName = useMemo(
    () => new Map(state.fields.map((field) => [field.name, field])),
    [state.fields],
  );

  if (!enabled) return null;

  const run = async () => {
    if (!file || busy) return;
    const request = buildAiFormFillRequest(
      state.fields,
      getValue,
      instructions,
    );
    if (request.fields.length === 0) {
      setError(
        t(
          "formFill.ai.noFillableFields",
          "This form has no fields that can be filled.",
        ),
      );
      return;
    }
    if (request.fields.length > MAX_AI_FIELDS) {
      setError(
        t("formFill.ai.tooManyFields", {
          max: MAX_AI_FIELDS,
          defaultValue:
            "This form has more than {{max}} fields, which is too many for Fill with AI.",
        }),
      );
      return;
    }
    const startedFor = fileIdRef.current;
    setBusy(true);
    setError(null);
    setReport(null);
    try {
      const proposal = await requestAiFormFill(file, request);
      if (fileIdRef.current !== startedFor) return;
      const values = applicableValues(request, proposal);
      values.forEach((value, name) => setValue(name, value));
      setReport(buildReport(request, values, proposal));
    } catch (err) {
      if (fileIdRef.current === startedFor) setError(failureMessage(err, t));
    } finally {
      setBusy(false);
    }
  };

  const displayName = (name: string) => fieldsByName.get(name)?.label || name;
  const showField = (name: string) =>
    onShowField(name, fieldsByName.get(name)?.widgets?.[0]?.pageIndex);

  return (
    <Collapsible
      open={open}
      onToggle={() => setOpen((o) => !o)}
      header={t("formFill.ai.title", "Fill with AI")}
    >
      <Stack gap="xs" mt="xs">
        <Textarea
          className={privateContentClassName}
          label={t(
            "formFill.ai.instructionsLabel",
            "Your details or instructions",
          )}
          placeholder={t(
            "formFill.ai.instructionsPlaceholder",
            "Name Jane Doe, born 02/04/1990, tick Yes for question 3",
          )}
          value={instructions}
          onChange={(e) => setInstructions(e.currentTarget.value)}
          autosize
          minRows={3}
          maxRows={8}
          maxLength={4000}
          disabled={busy}
        />
        <Button
          variant="secondary"
          size="sm"
          leftSection={<Icon name="sparkles" size={16} />}
          loading={busy}
          disabled={!file || !instructions.trim()}
          onClick={() => void run()}
        >
          {t("formFill.ai.button", "Fill with AI")}
        </Button>

        {error && (
          <Banner
            tone="danger"
            icon={<Icon name="triangle-alert" size={16} />}
            description={error}
          />
        )}

        {report && (
          <AiFillReportView
            report={report}
            displayName={displayName}
            onShowField={showField}
          />
        )}
      </Stack>
    </Collapsible>
  );
}

interface AiFillReportViewProps {
  report: AiFillReport;
  displayName: (fieldName: string) => string;
  onShowField: (fieldName: string) => void;
}

function AiFillReportView({
  report,
  displayName,
  onShowField,
}: AiFillReportViewProps) {
  const { t } = useTranslation();
  const fieldLinks = (names: string[]) =>
    names.map((name) => (
      <Button
        key={name}
        variant="quiet"
        size="sm"
        justify="start"
        overflow="wrap"
        onClick={() => onShowField(name)}
      >
        {displayName(name)}
      </Button>
    ));

  return (
    <Stack gap={6} className={privateContentClassName}>
      <Banner
        tone={report.filled.length ? "success" : "warning"}
        title={
          report.filled.length
            ? t("formFill.ai.filled", {
                count: report.filled.length,
                defaultValue: "Filled {{count}} fields",
              })
            : undefined
        }
        description={
          report.filled.length
            ? t(
                "formFill.ai.reviewHint",
                "Check the values below, then click Save. Nothing is written to the PDF until you save.",
              )
            : t(
                "formFill.ai.nothingFilled",
                "The AI did not fill any field. Check your instructions and try again.",
              )
        }
      />
      {report.filled.length > 0 && (
        <Stack gap={0}>{fieldLinks(report.filled)}</Stack>
      )}

      {report.rejected.length > 0 && (
        <>
          <Text size="xs" fw={600}>
            {t("formFill.ai.rejected", {
              count: report.rejected.length,
              defaultValue: "{{count}} values were not applied",
            })}
          </Text>
          {report.rejected.map((entry, i) => (
            <Text key={`${entry.fieldName}-${i}`} size="xs" c="dimmed">
              {displayName(entry.fieldName)}: “{entry.value}” (
              {t(`formFill.ai.reason.${entry.reason}`, entry.reason)})
            </Text>
          ))}
        </>
      )}

      {report.unusedDetails.length > 0 && (
        <>
          <Text size="xs" fw={600}>
            {t("formFill.ai.unusedDetails", "Details the AI could not place")}
          </Text>
          {report.unusedDetails.map((detail, i) => (
            <Text key={i} size="xs" c="dimmed">
              {detail}
            </Text>
          ))}
        </>
      )}

      {report.skipped.length > 0 && (
        <>
          <Text size="xs" fw={600}>
            {t("formFill.ai.skipped", {
              count: report.skipped.length,
              defaultValue: "{{count}} fields not changed by the AI",
            })}
          </Text>
          <Stack gap={0}>{fieldLinks(report.skipped)}</Stack>
        </>
      )}
    </Stack>
  );
}
