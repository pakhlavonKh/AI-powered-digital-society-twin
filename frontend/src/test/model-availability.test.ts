import { describe, expect, it } from "vitest";
import type { Capabilities } from "@/lib/api/v2";
import { configuredModelPresets, defaultLiveModel, resolveLiveModel } from "@/lib/modelAvailability";

function modelCapabilities(configured: Record<string, boolean>): Pick<Capabilities, "provider_key_present" | "model_provider_configured"> {
  return { provider_key_present: {}, model_provider_configured: configured };
}

describe("configured live model presets", () => {
  it("only lists presets for providers configured in the server environment", () => {
    expect(configuredModelPresets(modelCapabilities({ openai: true }))).toEqual([
      "openai/gpt-4o-mini",
      "openai/gpt-4o",
    ]);
  });

  it("includes local models only when their endpoints are configured", () => {
    expect(configuredModelPresets(modelCapabilities({ vllm: true, ollama: false }))).toEqual([
      "vllm/Qwen/Qwen3-4B",
    ]);
    expect(configuredModelPresets(modelCapabilities({ ollama: true }))).toEqual([
      "ollama/qwen3:4b",
      "ollama/llama3.2:1b",
    ]);
  });

  it("does not invent a default when no provider is configured", () => {
    const caps = modelCapabilities({});
    expect(defaultLiveModel(caps)).toBeNull();
    expect(resolveLiveModel("vllm/Qwen/Qwen3-4B", caps)).toBeNull();
  });
});
