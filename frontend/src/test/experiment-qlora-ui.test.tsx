import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

const mockCapabilities = vi.hoisted(() => ({
  current: {
    backends: {
      stub: { available: true, reasons: [] },
      matraix_fake: { available: true, reasons: [] },
      matraix_live: { available: false, reasons: ["No provider key."] },
      native_async_fake: { available: true, reasons: [] },
      native_async_live: { available: false, reasons: ["No provider key."] },
      calibrated_logit: { available: true, reasons: [] },
      local_qlora: {
        available: true,
        reasons: [""],
        adapters: ["qwen3_4b_empirical_v1", "qwen25_15b_empirical_v5"],
      },
    },
    provider_key_present: {},
    model_provider_configured: {},
  },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(""),
}));

vi.mock("@/components/national/common", () => ({
  useCapabilities: () => ({ data: mockCapabilities.current }),
  PopulationGate: ({ children }: { children: (id: string) => ReactNode }) => <>{children("pop-tr-2025")}</>,
}));

vi.mock("@/lib/population", () => ({
  useLinkPop: () => null,
}));

vi.mock("@/lib/useApi", () => ({
  useApi: () => ({ data: undefined, reload: vi.fn() }),
}));

const { default: NewExperimentPage } = await import("@/app/experiments/new/page");

describe("new experiment QLoRA selector", () => {
  beforeEach(() => {
    mockCapabilities.current.backends.native_async_live = {
      available: false,
      reasons: ["No provider or local endpoint is configured."],
    };
    mockCapabilities.current.model_provider_configured = {};
    mockCapabilities.current.backends.local_qlora = {
      available: true,
      reasons: [],
      adapters: ["qwen3_4b_empirical_v1", "qwen25_15b_empirical_v5"],
    };
  });

  it("selects a discovered local adapter and lets the user choose another", async () => {
    const user = userEvent.setup();
    render(<NewExperimentPage />);

    const engine = screen.getByLabelText("Execution Engine:");
    expect(within(engine).getAllByRole("option")).toHaveLength(3);
    expect(screen.getByRole("option", { name: "Local QLoRA" })).toBeEnabled();

    await user.selectOptions(engine, "local_qlora");

    const adapter = screen.getByLabelText("Trained adapter:");
    expect(adapter).toHaveValue("qlora/qwen3_4b_empirical_v1");
    await user.selectOptions(adapter, "qlora/qwen25_15b_empirical_v5");
    expect(adapter).toHaveValue("qlora/qwen25_15b_empirical_v5");
  });

  it("disables QLoRA when the backend reports no usable adapter", () => {
    mockCapabilities.current.backends.local_qlora = {
      available: false,
      reasons: ["No trained local QLoRA adapter checkpoint found."],
      adapters: [],
    };

    render(<NewExperimentPage />);

    expect(screen.getByRole("option", { name: "Local QLoRA — unavailable" })).toBeDisabled();
    expect(screen.getByText(/Local QLoRA unavailable: No trained local QLoRA adapter checkpoint found/)).toBeInTheDocument();
  });

  it("uses the single LLM option for a configured local vLLM endpoint", async () => {
    mockCapabilities.current.backends.native_async_live = {
      available: true,
      reasons: [],
    };
    mockCapabilities.current.model_provider_configured = { vllm: true };
    const user = userEvent.setup();
    render(<NewExperimentPage />);

    const engine = screen.getByLabelText("Execution Engine:");
    expect(within(engine).getAllByRole("option")).toHaveLength(3);
    await user.selectOptions(engine, "llm");

    expect(screen.getByLabelText("Live model identifier")).toHaveValue("vllm/Qwen/Qwen3-4B");
    expect(screen.getByText(/For local models/)).toBeInTheDocument();
    await user.clear(screen.getByLabelText("Live model identifier"));
    await user.type(screen.getByLabelText("Live model identifier"), "vllm/my-local-model");
    expect(screen.getByLabelText("Live model identifier")).toHaveValue("vllm/my-local-model");
  });
});
