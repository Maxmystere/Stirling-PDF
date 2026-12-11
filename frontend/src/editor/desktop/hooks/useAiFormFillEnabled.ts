import { useSaasAppConfig } from "@editor/hooks/useSaasAppConfig";
import { useAppConfig } from "@editor/contexts/AppConfigContext";
import { useAiEngineEnabled } from "@editor/hooks/useAiEngineEnabled";
import { useSaaSMode } from "@editor/hooks/useSaaSMode";

/** Read from the connected server, where the request goes, not the bundled local backend. */
export function useAiFormFillEnabled(): boolean {
  const cloudConfig = useSaasAppConfig();
  const { config } = useAppConfig();
  const saas = useSaaSMode();
  const aiEnabled = useAiEngineEnabled();
  return (
    aiEnabled && Boolean((saas ? cloudConfig : config)?.aiFeatures?.formFill)
  );
}
