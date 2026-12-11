export interface FormFillAiAssistProps {
  /** The PDF the Fill draft belongs to; null while editing is locked. */
  file: File | Blob | null;
  /** Select a field and scroll the viewer to it. */
  onShowField: (fieldName: string, pageIndex?: number) => void;
}

/** Fill with AI needs the AI engine, which only proprietary builds talk to. */
export function FormFillAiAssist(_props: FormFillAiAssistProps) {
  return null;
}
