"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { describeDetails, toApiError } from "@/lib/api/client";
import { useCapabilities } from "@/components/national/common";
import { Notice } from "@/components/Notices";
import { StatTile } from "@/components/StatTile";
import { Badge } from "@/components/StatusBadge";
import {
  v2,
  type CandidateV2CandidatesPage,
  type CandidateV2Record,
  type CandidateV2RunListItem,
  type CandidateV2RunResponse,
  type CandidateV2Status,
  type Capabilities,
} from "@/lib/api/v2";
import { fmtInt } from "@/lib/format";

const LLM_MODEL_PRESETS = [
  "openai/gpt-4o-mini",
  "openai/gpt-4o",
  "gemini/gemini-2.5-flash",
  "vllm/Qwen/Qwen3-4B",
  "ollama/qwen3:4b",
];

function formatErr(err: unknown): string {
  const apiErr = toApiError(err);
  const details = describeDetails(apiErr.details);
  return `${apiErr.message}${details.length > 0 ? ` (${details.join("; ")})` : ""}`;
}

function fmtNum(v: unknown, digits = 2): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "number") {
    if (!Number.isFinite(v)) return "—";
    return Number.isInteger(v) ? fmtInt(v) : v.toFixed(digits);
  }
  return String(v);
}

function fmtPctRatio(v: unknown): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  return `${(v * 100).toFixed(1)}%`;
}

function fmtTry(v: unknown): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  return `${fmtInt(Math.round(v))} TRY`;
}

function defaultLiveModel(caps?: Capabilities): string {
  const keys = caps?.provider_key_present ?? {};
  if (keys.openai) return "openai/gpt-4o-mini";
  if (keys.gemini || keys.google) return "gemini/gemini-2.5-flash";
  return "openai/gpt-4o-mini";
}

function evidenceTone(cls: string): "good" | "info" | "warn" | "neutral" | "crit" {
  if (cls === "observed" || cls === "empirical_marginal") return "good";
  if (cls === "statistical_transfer" || cls === "proxy") return "info";
  if (cls === "experimental") return "warn";
  return "neutral";
}

type ResultTab = "overview" | "evidence" | "stages" | "method_b" | "candidates";

export function CandidateV2Studio() {
  const caps = useCapabilities();
  const [status, setStatus] = useState<CandidateV2Status | null>(null);
  const [runsList, setRunsList] = useState<CandidateV2RunListItem[]>([]);
  const [activeRun, setActiveRun] = useState<CandidateV2RunResponse | null>(null);
  const [loadingInit, setLoadingInit] = useState(true);
  const [running, setRunning] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [tab, setTab] = useState<ResultTab>("overview");

  // Pipeline form controls
  const [size, setSize] = useState(200);
  const [seed, setSeed] = useState(42);
  const [originInput, setOriginInput] = useState("");
  const [snapshotId, setSnapshotId] = useState("");
  const [academicPreset, setAcademicPreset] = useState<"correlated" | "independent">("correlated");
  const [scoreKind, setScoreKind] = useState<"placement_score_obp_adjusted" | "raw_exam_score">(
    "placement_score_obp_adjusted",
  );
  const [economicPreset, setEconomicPreset] = useState<"reference" | "low_resource" | "high_resource">("reference");
  const [budgetMin, setBudgetMin] = useState("");
  const [budgetMax, setBudgetMax] = useState("");
  const [intelligencePreset, setIntelligencePreset] = useState<
    "reference" | "high_response" | "low_response" | "unconditional"
  >("reference");
  const [methodAPreset, setMethodAPreset] = useState<"stabilized" | "reference" | "stabilized_gap" | "missing_low">(
    "stabilized",
  );
  const [scenarioPreset, setScenarioPreset] = useState<
    "baseline" | "tuition_increase" | "grant" | "budget_cut_only" | "budget_cut_response"
  >("baseline");
  const [tuitionPct, setTuitionPct] = useState("");
  const [budgetPct, setBudgetPct] = useState("");
  const [grantTry, setGrantTry] = useState("");
  const [responseMode, setResponseMode] = useState<"" | "circumstances_only" | "behavioral_response">("");

  // Method B controls
  const [runMethodB, setRunMethodB] = useState(false);
  const [methodBMode, setMethodBMode] = useState<"offline" | "llm" | "qlora">("offline");
  const [methodBCount, setMethodBCount] = useState(10);
  const [methodBShortlist, setMethodBShortlist] = useState(30);
  const [methodBModel, setMethodBModel] = useState("openai/gpt-4o-mini");
  const [methodBQLoRAAdapter, setMethodBQLoRAAdapter] = useState("");
  const modelTouched = useRef(false);
  const qloraAdapterTouched = useRef(false);

  // Explorer filters
  const [candSearch, setCandSearch] = useState("");
  const [candScoreFilter, setCandScoreFilter] = useState("");
  const [candEconFilter, setCandEconFilter] = useState("");
  const [candStatusFilter, setCandStatusFilter] = useState("");
  const [candMethodBOnly, setCandMethodBOnly] = useState(false);
  const [candPageIdx, setCandPageIdx] = useState(0);
  const [candPageData, setCandPageData] = useState<CandidateV2CandidatesPage | null>(null);
  const [loadingCands, setLoadingCands] = useState(false);
  const [selectedCand, setSelectedCand] = useState<CandidateV2Record | null>(null);

  useEffect(() => {
    if (!modelTouched.current && caps.data) {
      setMethodBModel(defaultLiveModel(caps.data));
    }
  }, [caps.data]);

  useEffect(() => {
    let cancelled = false;
    async function init() {
      setLoadingInit(true);
      try {
        const [st, rl] = await Promise.all([
          v2<CandidateV2Status>("/candidates-v2/status"),
          v2<{ items: CandidateV2RunListItem[]; total: number }>("/candidates-v2/runs"),
        ]);
        if (cancelled) return;
        setStatus(st);
        if (st.default_snapshot_id) setSnapshotId(st.default_snapshot_id);
        const items = rl.items ?? [];
        setRunsList(items);
        if (items.length > 0) {
          const detail = await v2<CandidateV2RunResponse>(`/candidates-v2/runs/${encodeURIComponent(items[0].run_id)}`);
          if (!cancelled) {
            setActiveRun(detail);
            setSelectedCand(detail.candidates_preview?.[0] ?? null);
          }
        }
      } catch (e) {
        if (!cancelled) setErrorMsg(formatErr(e));
      } finally {
        if (!cancelled) setLoadingInit(false);
      }
    }
    void init();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!activeRun || tab !== "candidates") return;
    let cancelled = false;
    async function loadPage() {
      setLoadingCands(true);
      try {
        const res = await v2<CandidateV2CandidatesPage>(
          `/candidates-v2/runs/${encodeURIComponent(activeRun!.run_id)}/candidates`,
          {
            query: {
              score_type: candScoreFilter || undefined,
              resource_category: candEconFilter || undefined,
              status: candStatusFilter || undefined,
              has_method_b: candMethodBOnly ? true : undefined,
              q: candSearch.trim() || undefined,
              offset: candPageIdx * 25,
              limit: 25,
            },
          },
        );
        if (!cancelled) {
          setCandPageData(res);
          if (res.items.length === 0) {
            setSelectedCand(null);
          } else if (!selectedCand || !res.items.some((x) => x.candidate_id === selectedCand.candidate_id)) {
            setSelectedCand(res.items[0]);
          }
        }
      } catch (e) {
        if (!cancelled) setErrorMsg(formatErr(e));
      } finally {
        if (!cancelled) setLoadingCands(false);
      }
    }
    void loadPage();
    return () => {
      cancelled = true;
    };
  }, [activeRun, tab, candSearch, candScoreFilter, candEconFilter, candStatusFilter, candMethodBOnly, candPageIdx]);

  const methodBLlmReason = status?.method_b_llm && !status.method_b_llm.available
    ? status.method_b_llm.reasons[0] ?? "Live LLM execution unavailable."
    : null;
  const methodBQLoRAAdapters = status?.method_b_qlora?.adapters ?? [];
  const methodBQLoRAAvailable = status?.method_b_qlora?.available ?? false;
  const methodBQLoRAReason = methodBQLoRAAvailable
    ? null
    : status?.method_b_qlora?.reasons[0] ?? "No local QLoRA adapter is ready.";

  useEffect(() => {
    if (!qloraAdapterTouched.current && methodBQLoRAAdapters.length > 0) {
      setMethodBQLoRAAdapter(methodBQLoRAAdapters[0]);
    }
  }, [methodBQLoRAAdapters]);

  async function executePipeline() {
    setRunning(true);
    setErrorMsg(null);
    try {
      const originCodes = originInput
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const body = {
        size,
        seed,
        origin_scope: originCodes,
        academic_preset: academicPreset,
        score_kind: scoreKind,
        economic_preset: economicPreset,
        budget_min: budgetMin.trim() ? Number(budgetMin) : null,
        budget_max: budgetMax.trim() ? Number(budgetMax) : null,
        intelligence_preset: intelligencePreset,
        method_a_preset: methodAPreset,
        scenario_preset: scenarioPreset,
        tuition_change_pct: tuitionPct.trim() ? Number(tuitionPct) : null,
        budget_change_pct: budgetPct.trim() ? Number(budgetPct) : null,
        additional_grant: grantTry.trim() ? Number(grantTry) : null,
        response_mode: responseMode || null,
        run_method_b: runMethodB,
        method_b_mode: methodBMode,
        method_b_count: methodBCount,
        method_b_shortlist_size: methodBShortlist,
        method_b_model: !runMethodB
          ? null
          : methodBMode === "llm"
            ? methodBModel.trim() || "openai/gpt-4o-mini"
            : methodBMode === "qlora" ? `qlora/${methodBQLoRAAdapter}` : null,
        snapshot_id: snapshotId || null,
      };
      const res = await v2<CandidateV2RunResponse>("/candidates-v2/runs", {
        method: "POST",
        body,
      });
      setActiveRun(res);
      setCandPageData(null);
      setCandPageIdx(0);
      setSelectedCand(res.candidates_preview?.[0] ?? null);
      setRunsList((prev) => [
        {
          run_id: res.run_id,
          cohort_id: res.cohort_id,
          size: res.size,
          seed: res.seed,
          scenario_preset: scenarioPreset,
          academic_preset: academicPreset,
          economic_preset: economicPreset,
          intelligence_preset: intelligencePreset,
          method_a_preset: methodAPreset,
          run_method_b: runMethodB,
          method_b_mode: runMethodB ? methodBMode : null,
          generated_count: res.summary.method_a.generated,
          mean_list_length: res.summary.method_a.mean_length,
          created_at: res.created_at,
        },
        ...prev.filter((r) => r.run_id !== res.run_id),
      ]);
      setTab(runMethodB ? "method_b" : "overview");
    } catch (e) {
      setErrorMsg(formatErr(e));
    } finally {
      setRunning(false);
    }
  }

  async function inspectPastRun(runId: string) {
    setErrorMsg(null);
    try {
      const detail = await v2<CandidateV2RunResponse>(`/candidates-v2/runs/${encodeURIComponent(runId)}`);
      setActiveRun(detail);
      setCandPageData(null);
      setCandPageIdx(0);
      setSelectedCand(detail.candidates_preview?.[0] ?? null);
    } catch (e) {
      setErrorMsg(formatErr(e));
    }
  }

  const diagDem = (activeRun?.diagnostics?.demographics ?? {}) as Record<string, unknown>;
  const diagAcad = (activeRun?.diagnostics?.academic ?? {}) as Record<string, unknown>;
  const diagEcon = (activeRun?.diagnostics?.economic ?? {}) as Record<string, unknown>;
  const diagIntel = (activeRun?.diagnostics?.intelligence ?? {}) as Record<string, unknown>;

  const pairwiseRows = useMemo(() => {
    const pw = (diagAcad.pairwise ?? {}) as Record<
      string,
      { n?: number; generated_pearson?: number | null; configured_latent_correlation?: number }
    >;
    return Object.entries(pw).map(([pair, info]) => ({ pair, ...info }));
  }, [diagAcad]);

  const acadScoreTypes = useMemo(() => {
    const st = (diagAcad.score_types ?? {}) as Record<
      string,
      { scored_count?: number; mean?: number | null; observed_interval_count?: number; upper_tail_excluded_count?: number }
    >;
    return Object.entries(st).map(([scoreType, info]) => ({ scoreType, ...info }));
  }, [diagAcad]);

  return (
    <div className="stack" style={{ gap: 18 }}>
      {/* Scientific Checkpoint Disclosure */}
      <Notice tone="warn" title="Experimental Candidate v2 Checkpoint — Not Calibrated / Not Formal Eligibility">
        {status?.disclosure ??
          "Staged candidate enrichment (demographics → academic → economic → intelligence → Method A/B) preserves unknown fields as null, keeps statistical transfers explicit, and sets placement compatibility approved=false."}
      </Notice>

      {errorMsg ? <Notice tone="crit" title="Pipeline error:">{errorMsg}</Notice> : null}

      {/* Readiness & Verified Evidence Header */}
      <section className="card stack" aria-labelledby="cv2-status-h">
        <div className="card-head">
          <div>
            <span className="eyebrow">Evidence &amp; Registry Readiness</span>
            <h2 id="cv2-status-h">Candidate Population v2 Pipeline</h2>
          </div>
          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            {loadingInit ? (
              <Badge tone="neutral">Checking evidence…</Badge>
            ) : status?.available ? (
              <Badge tone="good">
                Evidence Verified ({status.evidence_files.filter((f) => f.verified).length} CSVs SHA-256 checked)
              </Badge>
            ) : (
              <Badge tone="crit">Evidence/Registry Unavailable</Badge>
            )}
            <Badge tone={status?.method_b_llm.available ? "info" : "neutral"}>
              Method B LLM: {status?.method_b_llm.available ? "Ready" : "Offline stub only"}
            </Badge>
            <Badge tone={methodBQLoRAAvailable ? "info" : "neutral"}>
              Method B QLoRA: {methodBQLoRAAvailable ? "Ready" : "Unavailable"}
            </Badge>
          </div>
        </div>

        {status && !status.available ? (
          <Notice tone="crit" title="Missing or unverified local inputs:">
            <ul style={{ margin: "6px 0 0 0", paddingLeft: 18 }}>
              {status.reasons.map((r, i) => (
                <li key={i} className="small">
                  {r}
                </li>
              ))}
            </ul>
          </Notice>
        ) : null}

        {/* Pipeline Builder Grid */}
        <div className="grid-3" style={{ gap: 12 }}>
          <div className="panel stack" style={{ padding: 12, gap: 8 }}>
            <strong className="small">Stage 1 · Demographics</strong>
            <div className="row" style={{ gap: 8 }}>
              <div className="field" style={{ flex: 1 }}>
                <label htmlFor="cv2-size">Cohort size</label>
                <input
                  id="cv2-size"
                  type="number"
                  min={20}
                  max={2000}
                  step={20}
                  value={size}
                  onChange={(e) => setSize(Math.max(20, Math.min(2000, Number(e.target.value) || 200)))}
                />
              </div>
              <div className="field" style={{ flex: 1 }}>
                <label htmlFor="cv2-seed">Seed</label>
                <input
                  id="cv2-seed"
                  type="number"
                  min={0}
                  max={999999}
                  value={seed}
                  onChange={(e) => setSeed(Math.max(0, Number(e.target.value) || 0))}
                />
              </div>
            </div>
            <div className="field">
              <label htmlFor="cv2-origin">Province plate filter (optional)</label>
              <input
                id="cv2-origin"
                value={originInput}
                placeholder="All 81 provinces (or e.g. 06, 34)"
                onChange={(e) => setOriginInput(e.target.value)}
              />
            </div>
          </div>

          <div className="panel stack" style={{ padding: 12, gap: 8 }}>
            <strong className="small">Stage 2 · Academic Enrichment</strong>
            <div className="field">
              <label htmlFor="cv2-acad-preset">Cross-score dependency</label>
              <select
                id="cv2-acad-preset"
                value={academicPreset}
                onChange={(e) => setAcademicPreset(e.target.value as "correlated" | "independent")}
              >
                <option value="correlated">Correlated (Gaussian copula r=0.45)</option>
                <option value="independent">Independent across score types</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="cv2-score-kind">ÖSYM score distribution kind</label>
              <select
                id="cv2-score-kind"
                value={scoreKind}
                onChange={(e) => setScoreKind(e.target.value as "placement_score_obp_adjusted" | "raw_exam_score")}
              >
                <option value="placement_score_obp_adjusted">Placement score (OBP adjusted)</option>
                <option value="raw_exam_score">Raw exam score</option>
              </select>
            </div>
          </div>

          <div className="panel stack" style={{ padding: 12, gap: 8 }}>
            <strong className="small">Stage 3 · Economics (Experimental)</strong>
            <div className="field">
              <label htmlFor="cv2-econ-preset">Budget tier preset</label>
              <select
                id="cv2-econ-preset"
                value={economicPreset}
                onChange={(e) => setEconomicPreset(e.target.value as "reference" | "low_resource" | "high_resource")}
              >
                <option value="reference">Reference (40k–300k TRY)</option>
                <option value="low_resource">Low resource (20k–150k TRY)</option>
                <option value="high_resource">High resource (80k–600k TRY)</option>
              </select>
            </div>
            <div className="row" style={{ gap: 8 }}>
              <div className="field" style={{ flex: 1 }}>
                <label htmlFor="cv2-bmin">Min TRY (opt.)</label>
                <input
                  id="cv2-bmin"
                  type="number"
                  placeholder="Preset"
                  value={budgetMin}
                  onChange={(e) => setBudgetMin(e.target.value)}
                />
              </div>
              <div className="field" style={{ flex: 1 }}>
                <label htmlFor="cv2-bmax">Max TRY (opt.)</label>
                <input
                  id="cv2-bmax"
                  type="number"
                  placeholder="Preset"
                  value={budgetMax}
                  onChange={(e) => setBudgetMax(e.target.value)}
                />
              </div>
            </div>
          </div>

          <div className="panel stack" style={{ padding: 12, gap: 8 }}>
            <strong className="small">Stage 4 · Intelligence &amp; Priorities</strong>
            <div className="field">
              <label htmlFor="cv2-intel-preset">Priority sensitivity profile</label>
              <select
                id="cv2-intel-preset"
                value={intelligencePreset}
                onChange={(e) =>
                  setIntelligencePreset(
                    e.target.value as "reference" | "high_response" | "low_response" | "unconditional",
                  )
                }
              >
                <option value="reference">Reference (conditional, coeff 1.0)</option>
                <option value="high_response">High financial response (coeff 2.0)</option>
                <option value="low_response">Low financial response (coeff 0.5)</option>
                <option value="unconditional">Unconditional priorities</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="cv2-snapshot">Ankara SQLite snapshot</label>
              <select id="cv2-snapshot" value={snapshotId} onChange={(e) => setSnapshotId(e.target.value)}>
                {(status?.snapshots ?? []).map((s) => (
                  <option key={s.snapshot_id} value={s.snapshot_id}>
                    {s.source_filename} ({s.verification_status})
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="panel stack" style={{ padding: 12, gap: 8 }}>
            <strong className="small">Stage 5 · Method A Preferences &amp; Scenario</strong>
            <div className="field">
              <label htmlFor="cv2-ma-preset">Method A configuration</label>
              <select
                id="cv2-ma-preset"
                value={methodAPreset}
                onChange={(e) =>
                  setMethodAPreset(e.target.value as "stabilized" | "reference" | "stabilized_gap" | "missing_low")
                }
              >
                <option value="stabilized">Stabilized catalog (exclude special conditions)</option>
                <option value="stabilized_gap">Stabilized + max utility gap 0.1</option>
                <option value="reference">Reference (keyword v2, neutral 0.5)</option>
                <option value="missing_low">Reference + low missing imputation (0.25)</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="cv2-scenario-preset">Economic scenario</label>
              <select
                id="cv2-scenario-preset"
                value={scenarioPreset}
                onChange={(e) =>
                  setScenarioPreset(
                    e.target.value as
                      | "baseline"
                      | "tuition_increase"
                      | "grant"
                      | "budget_cut_only"
                      | "budget_cut_response",
                  )
                }
              >
                <option value="baseline">Baseline (no shock)</option>
                <option value="tuition_increase">Foundation tuition +20%</option>
                <option value="grant">Additional annual grant +50,000 TRY</option>
                <option value="budget_cut_only">Budget -30% (circumstances only)</option>
                <option value="budget_cut_response">Budget -30% (behavioral response)</option>
              </select>
            </div>
          </div>

          <div className="panel stack" style={{ padding: 12, gap: 8 }}>
            <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
              <strong className="small">Stage 6 · Method B Shortlist &amp; Ranking</strong>
              <label className="row small" style={{ gap: 6, cursor: "pointer" }}>
                <input
                  id="cv2-run-mb"
                  type="checkbox"
                  checked={runMethodB}
                  onChange={(e) => setRunMethodB(e.target.checked)}
                />
                Enable
              </label>
            </div>
            <div className="field">
              <label htmlFor="cv2-mb-mode">Method B execution</label>
              <select
                id="cv2-mb-mode"
                disabled={!runMethodB}
                value={methodBMode}
                onChange={(e) => setMethodBMode(e.target.value as "offline" | "llm" | "qlora")}
              >
                <option value="offline">Offline Stub (0 real model calls)</option>
                <option value="llm" disabled={methodBLlmReason !== null} title={methodBLlmReason ?? undefined}>
                  Live LLM Ranked Runtime{methodBLlmReason ? " — unavailable" : ""}
                </option>
                <option
                  value="qlora"
                  disabled={!methodBQLoRAAvailable}
                  title={methodBQLoRAReason ?? undefined}
                >
                  Local QLoRA Iterative Ranking{methodBQLoRAAvailable ? "" : " — unavailable"}
                </option>
              </select>
            </div>
            {runMethodB && methodBMode === "llm" ? (
              <div className="row" style={{ gap: 6 }}>
                <select
                  aria-label="Method B LLM model preset"
                  className="small"
                  value={LLM_MODEL_PRESETS.includes(methodBModel) ? methodBModel : "__custom__"}
                  onChange={(e) => {
                    modelTouched.current = true;
                    if (e.target.value !== "__custom__") setMethodBModel(e.target.value);
                  }}
                >
                  {LLM_MODEL_PRESETS.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                  <option value="__custom__">Custom…</option>
                </select>
                <input
                  aria-label="Method B LLM model"
                  className="small"
                  style={{ flex: 1, minWidth: 110 }}
                  value={methodBModel}
                  onChange={(e) => {
                    modelTouched.current = true;
                    setMethodBModel(e.target.value);
                  }}
                />
              </div>
            ) : null}
            {runMethodB && methodBMode === "qlora" ? (
              <div className="row" style={{ gap: 6 }}>
                <label htmlFor="cv2-mb-qlora-adapter" className="small muted">
                  Trained adapter:
                </label>
                <select
                  id="cv2-mb-qlora-adapter"
                  className="small"
                  value={methodBQLoRAAdapter}
                  disabled={!methodBQLoRAAvailable}
                  onChange={(e) => {
                    qloraAdapterTouched.current = true;
                    setMethodBQLoRAAdapter(e.target.value);
                  }}
                >
                  {methodBQLoRAAdapters.map((adapter) => (
                    <option key={adapter} value={adapter}>{adapter}</option>
                  ))}
                </select>
                <span className="field-hint">
                  Builds a ranked list through repeated finite-choice scoring; no rationale is generated.
                </span>
              </div>
            ) : null}
            {runMethodB && status?.method_b_qlora && !methodBQLoRAAvailable ? (
              <p className="small muted" style={{ margin: 0 }}>
                Local QLoRA unavailable: {methodBQLoRAReason}
              </p>
            ) : null}
            <div className="row" style={{ gap: 8 }}>
              <div className="field" style={{ flex: 1 }}>
                <label htmlFor="cv2-mb-count">Subset count</label>
                <input
                  id="cv2-mb-count"
                  type="number"
                  min={1}
                  max={25}
                  disabled={!runMethodB}
                  value={methodBCount}
                  onChange={(e) => setMethodBCount(Math.max(1, Math.min(25, Number(e.target.value) || 10)))}
                />
              </div>
              <div className="field" style={{ flex: 1 }}>
                <label htmlFor="cv2-mb-shortlist">Shortlist</label>
                <input
                  id="cv2-mb-shortlist"
                  type="number"
                  min={5}
                  max={100}
                  disabled={!runMethodB}
                  value={methodBShortlist}
                  onChange={(e) => setMethodBShortlist(Math.max(5, Math.min(100, Number(e.target.value) || 30)))}
                />
              </div>
            </div>
          </div>
        </div>

        {/* Optional scenario overrides + Run CTA */}
        <details>
          <summary className="small">Custom scenario overrides (tuition %, budget %, grant TRY, response mode)</summary>
          <div className="details-body grid-4" style={{ gap: 10 }}>
            <div className="field">
              <label htmlFor="cv2-ov-tuition">Tuition change (%)</label>
              <input
                id="cv2-ov-tuition"
                type="number"
                placeholder="From preset"
                value={tuitionPct}
                onChange={(e) => setTuitionPct(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="cv2-ov-budget">Budget change (%)</label>
              <input
                id="cv2-ov-budget"
                type="number"
                placeholder="From preset"
                value={budgetPct}
                onChange={(e) => setBudgetPct(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="cv2-ov-grant">Additional grant (TRY)</label>
              <input
                id="cv2-ov-grant"
                type="number"
                placeholder="From preset"
                value={grantTry}
                onChange={(e) => setGrantTry(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="cv2-ov-resp">Response mode</label>
              <select
                id="cv2-ov-resp"
                value={responseMode}
                onChange={(e) => setResponseMode(e.target.value as "" | "circumstances_only" | "behavioral_response")}
              >
                <option value="">From preset</option>
                <option value="circumstances_only">Circumstances only</option>
                <option value="behavioral_response">Behavioral response</option>
              </select>
            </div>
          </div>
        </details>

        <div className="row" style={{ gap: 10, flexWrap: "wrap", alignItems: "center" }}>
          <button
            type="button"
            className="button primary"
            onClick={() => void executePipeline()}
            disabled={running || (status ? !status.available : false)}
          >
            {running ? "Running Staged v2 Pipeline…" : "Run Candidate v2 Pipeline"}
          </button>
          <span className="small muted">
            Runs Stages 1–5 deterministically (SHA-256 verified ÖSYM/MEB/YÖK evidence &rarr; 1,814 Ankara programs)
            {runMethodB
              ? ` + Method B (${methodBMode === "llm" ? methodBModel : methodBMode === "qlora" ? methodBQLoRAAdapter : "offline stub"})`
              : ""}
          </span>
        </div>
      </section>

      {/* Active Run Tabs & Results */}
      {activeRun ? (
        <section className="card stack" aria-labelledby="cv2-results-h">
          <div className="card-head">
            <div>
              <span className="eyebrow">Persisted Run · {activeRun.run_id}</span>
              <h3 id="cv2-results-h">Cohort {activeRun.cohort_id}</h3>
              <p className="small muted" style={{ margin: 0 }}>
                Size: {fmtInt(activeRun.size)} · Seed: {activeRun.seed} · Runtime:{" "}
                {String(activeRun.manifest.runtime_seconds ?? "—")}s · Snapshot programs:{" "}
                {fmtInt(activeRun.summary.method_a.program_count)}
              </p>
            </div>
            <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
              <Badge tone="warn">approved: {activeRun.summary.compatibility.approved_count}/{activeRun.size}</Badge>
              <Badge tone={activeRun.summary.method_a.stabilized ? "good" : "neutral"}>
                {activeRun.summary.method_a.stabilized ? "Stabilized v3" : "Keywords v2"}
              </Badge>
              <Badge tone="info">Scenario: {String(activeRun.summary.method_a.scenario.scenario_ref ?? "baseline")}</Badge>
            </div>
          </div>

          <div className="row" role="tablist" aria-label="Candidate v2 result views" style={{ gap: 6, flexWrap: "wrap" }}>
            {(
              [
                ["overview", "Overview & Method A"],
                ["evidence", `Evidence & Compatibility (${activeRun.summary.cohort.evidence.length})`],
                ["stages", "Stage 1–4 Diagnostics"],
                ["method_b", activeRun.summary.method_b ? "Method B Comparison ✓" : "Method B Comparison"],
                ["candidates", `Candidate Explorer (${fmtInt(activeRun.candidates_total)})`],
              ] as [ResultTab, string][]
            ).map(([k, label]) => (
              <button
                key={k}
                type="button"
                role="tab"
                aria-selected={tab === k}
                className={tab === k ? "button primary small" : "button small"}
                onClick={() => setTab(k)}
              >
                {label}
              </button>
            ))}
          </div>

          {/* TAB 1: OVERVIEW & METHOD A */}
          {tab === "overview" ? (
            <div className="stack" style={{ gap: 14 }}>
              <div className="tiles">
                <StatTile
                  label="Nonempty Preference Lists"
                  value={`${fmtInt(activeRun.summary.method_a.generated)} / ${fmtInt(activeRun.size)}`}
                  sub={`Empty: ${activeRun.summary.method_a.submitted_empty} · No feasible: ${activeRun.summary.method_a.no_feasible_alternatives}`}
                />
                <StatTile
                  label="Mean List Length"
                  value={fmtNum(activeRun.summary.method_a.mean_length, 2)}
                  sub={`Median: ${fmtNum(activeRun.summary.method_a.median_length, 1)}`}
                />
                <StatTile
                  label="Mean 1st-Choice Tuition"
                  value={fmtTry(activeRun.summary.method_a.mean_first_tuition_known)}
                  sub={`Interval-robust top choice: ${fmtInt(activeRun.summary.method_a.top_interval_robust)}`}
                />
                <StatTile
                  label="Retained Feature Coverage"
                  value={fmtPctRatio(activeRun.summary.method_a.mean_retained_weighted_coverage)}
                  sub={`Known tuition progs: ${fmtInt(activeRun.summary.method_a.feature_coverage.known_tuition)}/${fmtInt(activeRun.summary.method_a.feature_coverage.programs)}`}
                />
              </div>

              {activeRun.summary.baseline_comparison ? (
                <div className="panel stack" style={{ padding: 12, gap: 8 }}>
                  <strong className="small">Counterfactual Scenario vs Baseline Delta</strong>
                  <div className="tiles">
                    <StatTile
                      label="Generated Lists Delta"
                      value={`${activeRun.summary.baseline_comparison.generated_delta >= 0 ? "+" : ""}${activeRun.summary.baseline_comparison.generated_delta}`}
                      sub={`Base ${activeRun.summary.baseline_comparison.baseline_generated} → Policy ${activeRun.summary.baseline_comparison.policy_generated}`}
                    />
                    <StatTile
                      label="No Feasible Alternatives Delta"
                      value={`${activeRun.summary.baseline_comparison.no_feasible_delta >= 0 ? "+" : ""}${activeRun.summary.baseline_comparison.no_feasible_delta}`}
                      sub={`Base ${activeRun.summary.baseline_comparison.baseline_no_feasible} → Policy ${activeRun.summary.baseline_comparison.policy_no_feasible}`}
                    />
                    <StatTile
                      label="Mean List Length Delta"
                      value={fmtNum(activeRun.summary.baseline_comparison.mean_length_delta, 3)}
                      sub={`First-choice agreement: ${fmtPctRatio(activeRun.summary.baseline_comparison.pair_agreement?.first_choice_agreement)}`}
                    />
                    <StatTile
                      label="Top-5 Choice Overlap"
                      value={fmtPctRatio(activeRun.summary.baseline_comparison.pair_agreement?.mean_top5_overlap)}
                      sub={`Mean Jaccard: ${fmtNum(activeRun.summary.baseline_comparison.pair_agreement?.mean_jaccard, 3)}`}
                    />
                  </div>
                </div>
              ) : null}

              <div className="grid-2" style={{ gap: 12 }}>
                <div style={{ overflowX: "auto" }}>
                  <strong className="small">Top 1st-Choice Universities (Method A)</strong>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>University</th>
                        <th className="num">1st-choice count</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(activeRun.summary.method_a.first_choice_university).map(([uni, cnt]) => (
                        <tr key={uni}>
                          <td>{uni}</td>
                          <td className="num">{fmtInt(cnt)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div style={{ overflowX: "auto" }}>
                  <strong className="small">1st-Choice Subjects &amp; Scholarships</strong>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Subject</th>
                        <th className="num">Count</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(activeRun.summary.method_a.first_choice_subject).map(([subj, cnt]) => (
                        <tr key={subj}>
                          <td>{subj}</td>
                          <td className="num">{fmtInt(cnt)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          ) : null}

          {/* TAB 2: EVIDENCE & COMPATIBILITY V2 */}
          {tab === "evidence" ? (
            <div className="stack" style={{ gap: 14 }}>
              <Notice tone="warn" title="Compatibility Projection Audit (compatibility_v2.to_placement)">
                Strict ready: <strong>{activeRun.summary.compatibility.strict_ready_count}</strong> / {activeRun.size} ·
                Placement approved: <strong>{activeRun.summary.compatibility.approved_count}</strong> / {activeRun.size} (
                <code>approved</code> stays false because structural compatibility is not ÖSYM placement authorization).
              </Notice>

              <div className="grid-2" style={{ gap: 12 }}>
                <div className="panel stack" style={{ padding: 12 }}>
                  <strong className="small">Decision-Critical Missing Fields Blocking Strict Handoff</strong>
                  <ul style={{ margin: 0, paddingLeft: 18 }}>
                    {Object.entries(activeRun.summary.compatibility.critical_reason_counts).map(([reason, cnt]) => (
                      <li key={reason} className="small">
                        <strong>{reason}</strong>: {fmtInt(cnt)} candidates
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="panel stack" style={{ padding: 12 }}>
                  <strong className="small">Structural Limitations Retained Outside Placement Contract</strong>
                  <ul style={{ margin: 0, paddingLeft: 18 }}>
                    {activeRun.summary.compatibility.limitations.map((lim, idx) => (
                      <li key={idx} className="small muted">
                        {lim}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>

              <div style={{ overflowX: "auto" }}>
                <strong className="small">Canonical Evidence Classification Table</strong>
                <table className="table">
                  <thead>
                    <tr>
                      <th>Attribute / Layer</th>
                      <th>Classification</th>
                      <th>Method &amp; Period</th>
                      <th>Key Assumptions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {activeRun.summary.cohort.evidence.map((ev) => (
                      <tr key={ev.key}>
                        <td className="small">
                          <strong>{ev.key}</strong>
                          <div className="muted">{ev.attribute}</div>
                        </td>
                        <td>
                          <Badge tone={evidenceTone(ev.classification)}>{ev.classification}</Badge>
                        </td>
                        <td className="small">
                          {ev.method ?? "—"}
                          {ev.reference_period ? ` (${ev.reference_period})` : ""}
                        </td>
                        <td className="small muted">{ev.assumptions.join("; ") || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : null}

          {/* TAB 3: STAGE 1-4 DIAGNOSTICS */}
          {tab === "stages" ? (
            <div className="stack" style={{ gap: 14 }}>
              <div className="grid-2" style={{ gap: 12 }}>
                <div className="panel stack" style={{ padding: 12 }}>
                  <strong className="small">Stage 1 · Demographics Summary</strong>
                  <p className="small muted" style={{ margin: 0 }}>
                    Distinct provinces: {activeRun.summary.cohort.distinct_provinces} · Age known:{" "}
                    {activeRun.summary.cohort.age_known_count}/{activeRun.size} (mean{" "}
                    {fmtNum(activeRun.summary.cohort.age_mean, 1)}) · Validation scope:{" "}
                    {String(diagDem.validation_scope ?? "transfer checks")}
                  </p>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Top Provinces</th>
                        <th className="num">Candidates</th>
                      </tr>
                    </thead>
                    <tbody>
                      {activeRun.summary.cohort.top_provinces.slice(0, 6).map((p) => (
                        <tr key={p.province_code}>
                          <td>Province {p.province_code}</td>
                          <td className="num">{fmtInt(p.count)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="panel stack" style={{ padding: 12 }}>
                  <strong className="small">Stage 3 · Economics &amp; Stage 4 · Priority Leaders</strong>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Metric</th>
                        <th className="num">Value</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr>
                        <td>Budget mean / median</td>
                        <td className="num">
                          {fmtTry((diagEcon.budget as Record<string, unknown> | undefined)?.mean)} /{" "}
                          {fmtTry((diagEcon.budget as Record<string, unknown> | undefined)?.median)}
                        </td>
                      </tr>
                      <tr>
                        <td>Budget p10 – p90</td>
                        <td className="num">
                          {fmtTry((diagEcon.budget as Record<string, unknown> | undefined)?.p10)} –{" "}
                          {fmtTry((diagEcon.budget as Record<string, unknown> | undefined)?.p90)}
                        </td>
                      </tr>
                      <tr>
                        <td>Budget &harr; affordability corr</td>
                        <td className="num">
                          {fmtNum((diagIntel.associations as Record<string, unknown> | undefined)?.budget_affordability, 3)}
                        </td>
                      </tr>
                      <tr>
                        <td>Relocation flex &harr; location corr</td>
                        <td className="num">
                          {fmtNum((diagIntel.associations as Record<string, unknown> | undefined)?.relocation_location, 3)}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="grid-2" style={{ gap: 12 }}>
                <div style={{ overflowX: "auto" }}>
                  <strong className="small">Stage 2 · Score Type Coverage</strong>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Score Type</th>
                        <th className="num">Scored Candidates</th>
                        <th className="num">Mean Score</th>
                        <th className="num">Observed Interval Mass</th>
                      </tr>
                    </thead>
                    <tbody>
                      {acadScoreTypes.map((r) => (
                        <tr key={r.scoreType}>
                          <td>{r.scoreType}</td>
                          <td className="num">{fmtInt(r.scored_count)}</td>
                          <td className="num">{fmtNum(r.mean, 2)}</td>
                          <td className="num">{fmtInt(r.observed_interval_count)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div style={{ overflowX: "auto" }}>
                  <strong className="small">Stage 2 · Cross-Score Latent vs Generated Correlation</strong>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Pair</th>
                        <th className="num">Shared n</th>
                        <th className="num">Configured r</th>
                        <th className="num">Generated Pearson r</th>
                      </tr>
                    </thead>
                    <tbody>
                      {pairwiseRows.map((r) => (
                        <tr key={r.pair}>
                          <td>{r.pair}</td>
                          <td className="num">{fmtInt(r.n)}</td>
                          <td className="num">{fmtNum(r.configured_latent_correlation, 2)}</td>
                          <td className="num">{fmtNum(r.generated_pearson, 3)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          ) : null}

          {/* TAB 4: METHOD B COMPARISON */}
          {tab === "method_b" ? (
            <div className="stack" style={{ gap: 14 }}>
              {activeRun.summary.method_b ? (
                <>
                  <div className="tiles">
                    <StatTile
                      label="Method B Transport"
                      value={
                        activeRun.summary.method_b.transport === "live_llm_api"
                          ? "Live LLM"
                          : activeRun.summary.method_b.transport === "local_qlora_iterative"
                            ? "Local QLoRA"
                            : "Offline Stub"
                      }
                      sub={`${activeRun.summary.method_b.transport === "local_qlora_iterative" ? "Choice-scoring steps" : "Actual model calls"}: ${activeRun.summary.method_b.actual_model_calls}${activeRun.summary.method_b.model ? ` · ${activeRun.summary.method_b.model}` : ""}`}
                    />
                    <StatTile
                      label="Shortlist 1st-Choice Retained"
                      value={fmtPctRatio(activeRun.summary.method_b.shortlist_retention.full_first_retained)}
                      sub={`Top-3 retained: ${fmtPctRatio(activeRun.summary.method_b.shortlist_retention.full_top3_retained)}`}
                    />
                    <StatTile
                      label="Method A vs Method B 1st Choice"
                      value={fmtPctRatio(activeRun.summary.method_b.method_a_vs_method_b.first_choice_agreement)}
                      sub={`Top-5 overlap: ${fmtPctRatio(activeRun.summary.method_b.method_a_vs_method_b.mean_top5_overlap)}`}
                    />
                    <StatTile
                      label="Method A vs Method B Jaccard"
                      value={fmtNum(activeRun.summary.method_b.method_a_vs_method_b.mean_jaccard, 3)}
                      sub={`Shortlist size: ${activeRun.summary.method_b.shortlist_size} · Completed: ${activeRun.summary.method_b.completed}/${activeRun.summary.method_b.requested}`}
                    />
                  </div>
                  <div className="row">
                    <button
                      type="button"
                      className="button small primary"
                      onClick={() => {
                        setCandMethodBOnly(true);
                        setCandPageIdx(0);
                        setTab("candidates");
                      }}
                    >
                      Inspect Method B Candidates in Explorer &rarr;
                    </button>
                  </div>
                </>
              ) : (
                <Notice tone="info" title="Method B was not enabled for this run">
                  Check <strong>Enable</strong> under Stage 6 (Offline Stub, Live LLM, or Local QLoRA) and re-run to compare
                  independent shortlist retention and ranked lists against Method A.
                </Notice>
              )}
            </div>
          ) : null}

          {/* TAB 5: CANDIDATE EXPLORER V2 */}
          {tab === "candidates" ? (
            <div className="stack" style={{ gap: 12 }}>
              <div className="row" style={{ gap: 8, flexWrap: "wrap", alignItems: "flex-end" }}>
                <div className="field" style={{ flex: "1 1 200px" }}>
                  <label htmlFor="cv2-q">Search ID, province, interest, program</label>
                  <input
                    id="cv2-q"
                    value={candSearch}
                    placeholder="e.g. 06, engineering, Bilgisayar"
                    onChange={(e) => {
                      setCandSearch(e.target.value);
                      setCandPageIdx(0);
                    }}
                  />
                </div>
                <div className="field">
                  <label htmlFor="cv2-f-score">Score type</label>
                  <select
                    id="cv2-f-score"
                    value={candScoreFilter}
                    onChange={(e) => {
                      setCandScoreFilter(e.target.value);
                      setCandPageIdx(0);
                    }}
                  >
                    <option value="">All score types</option>
                    <option value="TYT">TYT</option>
                    <option value="SAY">SAY</option>
                    <option value="EA">EA</option>
                    <option value="SÖZ">SÖZ</option>
                    <option value="DİL">DİL</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="cv2-f-econ">Resource tier</label>
                  <select
                    id="cv2-f-econ"
                    value={candEconFilter}
                    onChange={(e) => {
                      setCandEconFilter(e.target.value);
                      setCandPageIdx(0);
                    }}
                  >
                    <option value="">All tiers</option>
                    <option value="low">low</option>
                    <option value="middle">middle</option>
                    <option value="high">high</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="cv2-f-status">Method A status</label>
                  <select
                    id="cv2-f-status"
                    value={candStatusFilter}
                    onChange={(e) => {
                      setCandStatusFilter(e.target.value);
                      setCandPageIdx(0);
                    }}
                  >
                    <option value="">Any status</option>
                    <option value="generated">generated</option>
                    <option value="submitted_empty">submitted_empty</option>
                    <option value="no_feasible_alternatives">no_feasible_alternatives</option>
                  </select>
                </div>
                {activeRun.summary.method_b ? (
                  <label className="row small" style={{ gap: 6, paddingBottom: 8 }}>
                    <input
                      type="checkbox"
                      checked={candMethodBOnly}
                      onChange={(e) => {
                        setCandMethodBOnly(e.target.checked);
                        setCandPageIdx(0);
                      }}
                    />
                    Has Method B
                  </label>
                ) : null}
              </div>

              <div className="grid-2" style={{ gap: 14, alignItems: "start" }}>
                <div className="stack" style={{ gap: 8 }}>
                  <div style={{ overflowX: "auto" }}>
                    <table className="table" aria-label="Candidate v2 records">
                      <thead>
                        <tr>
                          <th>Candidate</th>
                          <th>Budget</th>
                          <th>Method A Top Choice</th>
                          <th className="num">Choices</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(candPageData?.items ?? activeRun.candidates_preview).length === 0 ? (
                          <tr>
                            <td colSpan={4} className="small muted">
                              No matching candidates for the selected filters.
                            </td>
                          </tr>
                        ) : (candPageData?.items ?? activeRun.candidates_preview).map((c) => {
                          const isSelected = selectedCand?.candidate_id === c.candidate_id;
                          const topA = c.method_a.choices[0];
                          return (
                            <tr
                              key={c.candidate_id}
                              style={isSelected ? { background: "rgba(37, 99, 235, 0.14)" } : undefined}
                            >
                              <td className="small">
                                <button
                                  type="button"
                                  className="button small"
                                  onClick={() => setSelectedCand(c)}
                                >
                                  {c.candidate_id}
                                </button>
                                <div className="muted">
                                  Prov {c.demographics.home_province ?? "—"} · {c.demographics.sex ?? "—"} · Age{" "}
                                  {c.demographics.age ?? c.demographics.age_source_bin ?? "—"}
                                </div>
                              </td>
                              <td className="small">
                                <div>{fmtTry(c.circumstances.annual_education_budget)}</div>
                                <div className="muted">{c.circumstances.household_resource_category ?? "—"}</div>
                              </td>
                              <td className="small">
                                {topA ? (
                                  <>
                                    <div>{topA.program_name}</div>
                                    <div className="muted">{topA.university_name}</div>
                                  </>
                                ) : (
                                  <Badge tone="neutral">{c.method_a.status}</Badge>
                                )}
                              </td>
                              <td className="num">
                                {c.method_a.choice_count}
                                {c.method_b ? <div className="small muted">B: {c.method_b.choice_count}</div> : null}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
                    <span className="small muted">
                      {loadingCands
                        ? "Loading candidates…"
                        : (candPageData?.total ?? activeRun.candidates_total) === 0
                          ? "Showing 0 of 0 matching"
                          : `Showing ${candPageIdx * 25 + 1}–${Math.min(
                              (candPageIdx + 1) * 25,
                              candPageData?.total ?? activeRun.candidates_total,
                            )} of ${fmtInt(candPageData?.total ?? activeRun.candidates_total)} matching`}
                    </span>
                    <div className="row" style={{ gap: 6 }}>
                      <button
                        type="button"
                        className="button small"
                        disabled={candPageIdx === 0}
                        onClick={() => setCandPageIdx((p) => Math.max(0, p - 1))}
                      >
                        Prev
                      </button>
                      <button
                        type="button"
                        className="button small"
                        disabled={(candPageIdx + 1) * 25 >= (candPageData?.total ?? activeRun.candidates_total)}
                        onClick={() => setCandPageIdx((p) => p + 1)}
                      >
                        Next
                      </button>
                    </div>
                  </div>
                </div>

                {/* Selected Candidate Deep-Dive Inspector */}
                {selectedCand ? (
                  <div className="panel stack" style={{ padding: 14, gap: 10 }} aria-label="Selected v2 candidate inspector">
                    <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
                      <strong>{selectedCand.candidate_id}</strong>
                      <Badge tone="warn">approved: {String(selectedCand.compatibility.approved)}</Badge>
                    </div>

                    <div className="small">
                      <strong>Demographics:</strong> Province {selectedCand.demographics.home_province ?? "—"} ·{" "}
                      {selectedCand.demographics.sex ?? "—"} · Age{" "}
                      {selectedCand.demographics.age ?? selectedCand.demographics.age_source_bin ?? "—"} ·{" "}
                      {selectedCand.demographics.educational_background ?? "unknown education"}
                    </div>

                    <div>
                      <strong className="small">Stage 2 · Exam Scores &amp; Approximate Brackets</strong>
                      <table className="table">
                        <thead>
                          <tr>
                            <th>Type</th>
                            <th className="num">Score</th>
                            <th className="num">Est. Rank Bracket</th>
                            <th className="num">Cohort Rank</th>
                          </tr>
                        </thead>
                        <tbody>
                          {selectedCand.academic.results.map((r) => (
                            <tr key={r.raw_score_type}>
                              <td>{r.score_type}</td>
                              <td className="num">{fmtNum(r.score, 2)}</td>
                              <td className="num">
                                {r.estimated_rank_lower_bound && r.estimated_rank_upper_bound
                                  ? `${fmtInt(r.estimated_rank_lower_bound)}–${fmtInt(r.estimated_rank_upper_bound)}`
                                  : "—"}
                              </td>
                              <td className="num">{fmtInt(r.cohort_rank)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    {selectedCand.priorities ? (
                      <div className="small stack" style={{ gap: 4 }}>
                        <strong>Stage 4 · Priorities &amp; Interests</strong>
                        <div>Interests: {selectedCand.priorities.interests.join(" > ") || "none"}</div>
                        <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                          {Object.entries(selectedCand.priorities.weights).map(([f, w]) => (
                            <Badge key={f} tone="neutral">
                              {f}: {(w * 100).toFixed(1)}%
                            </Badge>
                          ))}
                        </div>
                      </div>
                    ) : null}

                    <div>
                      <strong className="small">Stage 5 · Method A Preferences ({selectedCand.method_a.status})</strong>
                      <ol style={{ margin: "6px 0 0 0", paddingLeft: 18 }}>
                        {selectedCand.method_a.choices.slice(0, 8).map((ch) => (
                          <li key={ch.program_code} className="small">
                            <strong>{ch.program_name}</strong> ({ch.university_name ?? ch.program_code}) ·{" "}
                            {ch.score_type ?? "—"} · {fmtTry(ch.tuition)}
                            {ch.utility !== null && ch.utility !== undefined ? ` · u=${ch.utility.toFixed(3)}` : ""}
                          </li>
                        ))}
                      </ol>
                    </div>

                    {selectedCand.method_b ? (
                      <div>
                        <strong className="small">
                          Stage 6 · Method B ({selectedCand.method_b.method} · {selectedCand.method_b.status})
                        </strong>
                        {selectedCand.method_b.choices.length > 0 ? (
                          <ol style={{ margin: "6px 0 0 0", paddingLeft: 18 }}>
                            {selectedCand.method_b.choices.slice(0, 8).map((ch) => (
                              <li key={ch.program_code} className="small">
                                <strong>{ch.program_name}</strong> ({ch.university_name ?? ch.program_code})
                              </li>
                            ))}
                          </ol>
                        ) : (
                          <p className="small muted" style={{ margin: "4px 0 0 0" }}>
                            {selectedCand.method_b.diagnostics.join("; ") || "No choices recorded."}
                          </p>
                        )}
                      </div>
                    ) : null}

                    {selectedCand.compatibility.critical.length > 0 ? (
                      <div className="small muted">
                        <strong>Strict handoff blockers:</strong> {selectedCand.compatibility.critical.join("; ")}
                      </div>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </div>
          ) : null}
        </section>
      ) : null}

      {/* Past Pipeline Runs History */}
      {runsList.length > 0 ? (
        <section className="card stack" aria-labelledby="cv2-hist-h">
          <h3 id="cv2-hist-h">Saved Candidate v2 Pipeline Runs</h3>
          <div style={{ overflowX: "auto" }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Size / Seed</th>
                  <th>Scenario</th>
                  <th>Method A / B</th>
                  <th>Generated Lists</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {runsList.map((r) => (
                  <tr key={r.run_id}>
                    <td className="small">
                      <strong>{r.cohort_id}</strong>
                      <div className="muted">{r.run_id}</div>
                    </td>
                    <td className="small">
                      {fmtInt(r.size)} · seed {r.seed}
                    </td>
                    <td className="small">{r.scenario_preset ?? "baseline"}</td>
                    <td className="small">
                      {r.method_a_preset ?? "stabilized"}
                      {r.run_method_b ? ` + B (${r.method_b_mode ?? "offline"})` : ""}
                    </td>
                    <td className="small">
                      {fmtInt(r.generated_count)} (mean len {fmtNum(r.mean_list_length, 1)})
                    </td>
                    <td>
                      <button
                        type="button"
                        className="button small"
                        onClick={() => void inspectPastRun(r.run_id)}
                      >
                        Open
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
    </div>
  );
}
