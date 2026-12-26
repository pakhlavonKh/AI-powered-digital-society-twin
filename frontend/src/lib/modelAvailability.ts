import type { Capabilities } from "@/lib/api/v2";

export const MODEL_PRESETS = [
  "openai/gpt-4o-mini",
  "openai/gpt-4o",
  "anthropic/claude-3-5-sonnet-latest",
  "gemini/gemini-2.5-flash",
  "vllm/Qwen/Qwen3-4B",
  "ollama/qwen3:4b",
  "ollama/llama3.2:1b",
];

type ModelCapabilities = Pick<Capabilities, "provider_key_present" | "model_provider_configured">;

export function configuredModelPresets(caps?: ModelCapabilities): string[] {
  if (!caps) return [];
  const configured = caps.model_provider_configured ?? caps.provider_key_present;
  return MODEL_PRESETS.filter((model) => Boolean(configured[model.split("/", 1)[0]]));
}

export function defaultLiveModel(caps?: ModelCapabilities): string | null {
  return configuredModelPresets(caps)[0] ?? null;
}

export function resolveLiveModel(model: string | null | undefined, caps?: ModelCapabilities): string | null {
  const configured = configuredModelPresets(caps);
  if (model && (!MODEL_PRESETS.includes(model) || configured.includes(model))) return model;
  return defaultLiveModel(caps);
}
