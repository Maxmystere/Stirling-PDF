import { useAppConfig } from "@editor/contexts/AppConfigContext";

/** Whether Fill with AI can run against the server this app talks to. */
export function useAiFormFillEnabled(): boolean {
  const { config } = useAppConfig();
  return Boolean(config?.aiEngineEnabled && config.aiFeatures?.formFill);
}
