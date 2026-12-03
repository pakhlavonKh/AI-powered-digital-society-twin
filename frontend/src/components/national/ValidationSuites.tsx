"use client";

import { useState } from "react";
import { toApiError, type ApiError } from "@/lib/api/client";
import {
  v2,
  type BehavioralGatesResponse,
  type DemographicBacktestResponse,
  type HeldoutValidationReport,
  type ProjectConfidenceScorecardResponse,
  type ProspectiveForecastListResponse,
  type ProspectiveForecastRecord,
} from "@/lib/api/v2";
import { fmtDecimal, fmtInt, fmtPct, fmtPp } from "@/lib/format";
import { useApi } from "@/lib/useApi";
import { Notice } from "@/components/Notices";
import { ErrorState, Loading } from "@/components/States";
import { StatTile } from "@/components/StatTile";
import { Badge } from "@/components/StatusBadge";

const DEFAULT_GATE_REFERENCE_PAYLOAD = {
  adherence_records: [
    { age: 70, concession_eligibility: "65plus_free_law_4736", choice: "maintain_usage", confidence: 0.92, domain: "transit_fare_policy" },
    { age: 68, concession_eligibility: "65plus_free_law_4736", choice: "maintain_usage", confidence: 0.90, domain: "transit_fare_policy" },
    { age: 35, unavailable_fields: ["car_ownership", "household_income_try"], choice: "ABSTAIN", confidence: 0.18, domain: "transit_fare_policy" },
  ],
  paraphrase_distributions: [
    { maintain_usage: 0.42, reduce_optional_trips: 0.48, switch_to_private_car_or_taxi: 0.10 },
    { maintain_usage: 0.40, reduce_optional_trips: 0.49, switch_to_private_car_or_taxi: 0.11 },
    { maintain_usage: 0.43, reduce_optional_trips: 0.47, switch_to_private_car_or_taxi: 0.10 },
  ],
  baseline_distribution: { maintain_usage: 0.42, reduce_optional_trips: 0.48, switch_to_private_car_or_taxi: 0.10 },
  ablated_distribution: { maintain_usage: 0.40, reduce_optional_trips: 0.49, switch_to_private_car_or_taxi: 0.11 },
  option_ids: ["maintain_usage", "reduce_optional_trips", "switch_to_private_car_or_taxi"],
  predicted_probs: [
    [0.95, 0.03, 0.02],
    [0.94, 0.04, 0.02],
    [0.03, 0.94, 0.03],
    [0.02, 0.04, 0.94],
    [0.95, 0.03, 0.02],
    [0.03, 0.94, 0.03],
  ],
  target_indices: [0, 0, 1, 2, 0, 1],
  conformal_y_true: [10.0, 12.0, 15.0, 11.0, 14.0, 13.0, 16.0, 9.0, 12.5, 13.5],
  conformal_lower: [8.0, 10.0, 13.0, 9.0, 12.0, 11.0, 14.0, 7.0, 10.5, 11.5],
  conformal_upper: [12.0, 14.0, 17.0, 13.0, 16.0, 15.0, 18.0, 11.0, 14.5, 15.5],
  baseline_members: [
    { age: 70, concession_eligible: true, car_ownership: false, income_quintile: 2, urbanicity: "centre" },
    { age: 68, concession_eligible: true, car_ownership: false, income_quintile: 2, urbanicity: "centre" },
    { age: 21, labour_status: "student", concession_eligible: true, car_ownership: false, income_quintile: 1, urbanicity: "centre" },
    { age: 35, labour_status: "employed", car_ownership: true, income_quintile: 5, urbanicity: "centre" },
    { age: 42, labour_status: "employed", car_ownership: false, income_quintile: 3, urbanicity: "centre" },
  ],
  baseline_primary_choices: [
    "maintain_usage",
    "maintain_usage",
    "reduce_optional_trips",
    "reduce_optional_trips",
    "reduce_optional_trips",
  ],
  tariff_change_pct: 20.0,
};

export function HeldoutValidationPanel({ populationId }: { populationId: string }) {
  const [targetYear, setTargetYear] = useState<string>("");
  const yrQuery = targetYear.trim() ? Number(targetYear.trim()) : undefined;
  const key = `v2:heldout:${populationId}:${yrQuery ?? "same"}`;
  const heldout = useApi(key, (signal) =>
    v2<HeldoutValidationReport>(`/populations/${populationId}/heldout-validation`, {
      query: yrQuery ? { target_reference_year: yrQuery } : undefined,
      signal,
    }),
  );

  return (
    <div className="stack">
      <Notice tone="info" title="Out-of-sample held-out validation">
        Evaluates uncalibrated or excluded TÜİK margins and optional cross-year census comparisons without refitting weights.
      </Notice>

      <div className="row" style={{ gap: 12, alignItems: "flex-end", flexWrap: "wrap" }}>
        <div className="field" style={{ maxWidth: 240 }}>
          <label htmlFor="heldout-year">Target evaluation year (optional cross-year)</label>
          <select id="heldout-year" value={targetYear} onChange={(e) => setTargetYear(e.target.value)}>
            <option value="">Same reference year (uncalibrated margins)</option>
            <option value="2024">Cross-year against 2024 controls</option>
            <option value="2025">Cross-year against 2025 controls</option>
          </select>
        </div>
        <button type="button" className="button small" onClick={heldout.reload}>
          Recompute Held-Out Metrics
        </button>
      </div>

      {heldout.error ? <ErrorState error={heldout.error} onRetry={heldout.reload} what="held-out validation" /> : null}
      {!heldout.data ? (
        <Loading what="held-out validation report" />
      ) : (
        <>
          <div className="tiles">
            <StatTile label="Evaluation Mode" value={heldout.data.evaluation_mode.replaceAll("_", " ")} sub={`${heldout.data.base_reference_year} → ${heldout.data.evaluation_year}`} />
            <StatTile label="Held-Out Tables" value={fmtInt(heldout.data.heldout_table_count)} sub="Excluded or future-year tables" />
            <StatTile label="Mean Weighted TVD" value={heldout.data.summary.mean_tvd_weighted !== null ? fmtDecimal(heldout.data.summary.mean_tvd_weighted, 4) : "–"} sub="Lower indicates closer marginal alignment" />
            <StatTile label="Mean Weighted JSD" value={heldout.data.summary.mean_jsd_weighted !== null ? fmtDecimal(heldout.data.summary.mean_jsd_weighted, 5) : "–"} sub="Jensen-Shannon divergence" />
          </div>

          <section className="card stack" aria-labelledby="heldout-tbl-h">
            <h2 id="heldout-tbl-h">National held-out table summary</h2>
            {heldout.data.national_tables.length === 0 ? (
              <p className="small muted">All available control tables for {heldout.data.evaluation_year} were imposed during calibration.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <caption>Held-out tables compared against official TÜİK cells without weight refitting.</caption>
                  <thead>
                    <tr>
                      <th>Table</th>
                      <th>Attribute</th>
                      <th>Provinces</th>
                      <th className="num">Weighted TVD</th>
                      <th className="num">Weighted JSD</th>
                      <th className="num">SRMSE</th>
                      <th className="num">Max |pp error|</th>
                    </tr>
                  </thead>
                  <tbody>
                    {heldout.data.national_tables.map((t) => (
                      <tr key={t.table_id}>
                        <th><code>{t.table_id}</code></th>
                        <td className="small">{t.attribute ?? "–"}</td>
                        <td className="num">{fmtInt(t.provinces?.length ?? 0)}</td>
                        <td className="num">{t.summary ? fmtDecimal(t.summary.tvd_weighted, 4) : "–"}</td>
                        <td className="num">{t.summary?.jsd_weighted != null ? fmtDecimal(t.summary.jsd_weighted, 5) : "–"}</td>
                        <td className="num">{t.summary?.srmse_weighted != null ? fmtDecimal(t.summary.srmse_weighted, 4) : "–"}</td>
                        <td className="num">{t.summary ? fmtPp(t.summary.max_abs_pp_error_weighted, 3) : "–"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}

export function DemographicBacktestPanel() {
  const [trainEndYear, setTrainEndYear] = useState(2023);
  const [calibrationYear, setCalibrationYear] = useState(2024);
  const [testYear, setTestYear] = useState(2025);
  const [alpha, setAlpha] = useState(0.10);
  const [modelBackend, setModelBackend] = useState<"ridge" | "lightgbm">("ridge");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<ApiError | null>(null);
  const [result, setResult] = useState<DemographicBacktestResponse | null>(null);

  const runBacktest = async () => {
    setLoading(true);
    setErr(null);
    try {
      const res = await v2<DemographicBacktestResponse>("/forecasting/demographics/backtest", {
        method: "POST",
        body: {
          train_end_year: trainEndYear,
          calibration_year: calibrationYear,
          test_year: testYear,
          alpha,
          ridge_alpha: 8.0,
          model_backend: modelBackend,
        },
      });
      setResult(res);
    } catch (e) {
      setErr(toApiError(e));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="stack">
      <Notice tone="info" title="Strict Ex-Ante TÜİK Demographic Backtest (Cohort-Component + CQR)">
        Trains strictly up to the training cutoff year, calibrates Conformalized Quantile Regression (CQR) residuals on the validation year, and scores out-of-time provincial predictions on the held-out census year against TÜİK official projections.
      </Notice>

      <section className="card stack" aria-labelledby="cqr-ctrl-h">
        <div className="card-head">
          <h2 id="cqr-ctrl-h">Rolling temporal split &amp; quantile model</h2>
          <button type="button" className="button primary" onClick={runBacktest} disabled={loading}>
            {loading ? "Running ex-ante backtest…" : "Run 2024 → 2025 Demographic Backtest"}
          </button>
        </div>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="cqr-train-end">Train end year (cutoff)</label>
            <input id="cqr-train-end" type="number" min={2018} max={2029} value={trainEndYear} onChange={(e) => setTrainEndYear(Number(e.target.value) || 2023)} />
          </div>
          <div className="field">
            <label htmlFor="cqr-cal-year">Conformal calibration year</label>
            <input id="cqr-cal-year" type="number" min={2019} max={2029} value={calibrationYear} onChange={(e) => setCalibrationYear(Number(e.target.value) || 2024)} />
          </div>
          <div className="field">
            <label htmlFor="cqr-test-year">Held-out test year</label>
            <input id="cqr-test-year" type="number" min={2020} max={2030} value={testYear} onChange={(e) => setTestYear(Number(e.target.value) || 2025)} />
          </div>
          <div className="field">
            <label htmlFor="cqr-alpha">Conformal alpha (1 - coverage)</label>
            <input id="cqr-alpha" type="number" min={0.01} max={0.5} step={0.05} value={alpha} onChange={(e) => setAlpha(Math.min(0.5, Math.max(0.01, Number(e.target.value) || 0.1)))} />
          </div>
          <div className="field">
            <label htmlFor="cqr-backend">Quantile regressor backend</label>
            <select id="cqr-backend" value={modelBackend} onChange={(e) => setModelBackend(e.target.value as "ridge" | "lightgbm")}>
              <option value="ridge">Quantile Ridge (L2 IRLS)</option>
              <option value="lightgbm">LightGBM Quantile Boosting</option>
            </select>
          </div>
        </div>
      </section>

      {err ? <ErrorState error={err} onRetry={runBacktest} what="demographic backtest" /> : null}

      {result ? (
        <div className="stack">
          <div className="tiles">
            <StatTile
              label="Conformal PICP"
              value={fmtPct(result.test_metrics.picp, 1)}
              sub={`Nominal ${(result.test_metrics.nominal_coverage * 100).toFixed(0)}% (n=${result.test_metrics.n_provinces} provinces)`}
            />
            <StatTile
              label="Forecast MAPE"
              value={`${result.test_metrics.mape_pct.toFixed(3)}%`}
              sub={
                result.test_metrics.tuik_official_mape_pct !== null
                  ? `vs TÜİK official ${result.test_metrics.tuik_official_mape_pct.toFixed(3)}%`
                  : `MAE ${fmtInt(result.test_metrics.mae_persons)} persons`
              }
            />
            <StatTile
              label="Mean Interval Width"
              value={`${result.test_metrics.mpiw_relative_pct.toFixed(2)}%`}
              sub={`${fmtInt(result.test_metrics.mpiw_persons)} persons average width`}
            />
            <StatTile
              label="Age × Sex Drift"
              value={result.test_metrics.mean_age_sex_tvd !== null ? fmtDecimal(result.test_metrics.mean_age_sex_tvd, 4) : "–"}
              sub={`Pinball loss ${result.test_metrics.mean_pinball_loss.toFixed(5)} · leakage blocked: ${String(result.temporal_protocol.future_leakage_prevented)}`}
            />
          </div>

          <section className="card stack" aria-labelledby="cqr-prov-h">
            <h2 id="cqr-prov-h">Provincial {result.temporal_protocol.test_year} predictions &amp; CQR intervals</h2>
            <div className="table-wrap">
              <table>
                <caption>Out-of-time {result.temporal_protocol.test_year} forecast starting from as-of {result.temporal_protocol.test_as_of_year}.</caption>
                <thead>
                  <tr>
                    <th>Province</th>
                    <th className="num">Base ({result.temporal_protocol.test_as_of_year})</th>
                    <th className="num">Actual ({result.temporal_protocol.test_year})</th>
                    <th className="num">Forecast Point</th>
                    <th className="num">CQR Lower</th>
                    <th className="num">CQR Upper</th>
                    <th className="num">MAPE</th>
                    <th>Covered</th>
                  </tr>
                </thead>
                <tbody>
                  {result.province_forecasts.slice(0, 25).map((row) => (
                    <tr key={row.province_code}>
                      <th><code>{row.province_code}</code></th>
                      <td className="num">{fmtInt(row.base_total)}</td>
                      <td className="num">{fmtInt(row.actual_total)}</td>
                      <td className="num">{fmtInt(row.predicted_total)}</td>
                      <td className="num">{fmtInt(row.ci_lower)}</td>
                      <td className="num">{fmtInt(row.ci_upper)}</td>
                      <td className="num">{row.mape_pct.toFixed(3)}%</td>
                      <td>
                        {row.covered ? <Badge tone="good" glyph="✓">Covered</Badge> : <Badge tone="crit" glyph="×">Miss</Badge>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      ) : null}
    </div>
  );
}

export function BehavioralGatesPanel() {
  const [calibratedDeclared, setCalibratedDeclared] = useState(true);
  const [maxEce, setMaxEce] = useState(0.08);
  const [maxParaShift, setMaxParaShift] = useState(0.05);
  const [alpha, setAlpha] = useState(0.10);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<ApiError | null>(null);
  const [report, setReport] = useState<BehavioralGatesResponse | null>(null);

  const evaluateGates = async () => {
    setLoading(true);
    setErr(null);
    try {
      const res = await v2<BehavioralGatesResponse>("/validation/behavioral-gates", {
        method: "POST",
        body: {
          ...DEFAULT_GATE_REFERENCE_PAYLOAD,
          calibrated_declared: calibratedDeclared,
          conformal_alpha: alpha,
          max_ece: maxEce,
          max_paraphrase_shift: maxParaShift,
          require_all_gates: true,
        },
      });
      setReport(res);
    } catch (e) {
      setErr(toApiError(e));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="stack">
      <Notice tone="info" title="Phase 4 Automated Pre-Publish Behavioral &amp; Uncertainty Gates">
        Verifies Law 4736 65+ adherence, unavailable-field abstention, prompt paraphrase stability (&le; 5%), district-label bias ablation, ECE/Brier calibration bounds, Conformal PICP &ge; 1 &minus; &alpha;, and 3-engine Rule/Logit JSD consistency before release.
      </Notice>

      <section className="card stack" aria-labelledby="gates-ctrl-h">
        <div className="card-head">
          <h2 id="gates-ctrl-h">Gate thresholds &amp; release check</h2>
          <button type="button" className="button primary" onClick={evaluateGates} disabled={loading}>
            {loading ? "Evaluating gates…" : "Evaluate All 6 Validation Gates"}
          </button>
        </div>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="gate-ece">Max ECE</label>
            <input id="gate-ece" type="number" min={0.01} max={1.0} step={0.01} value={maxEce} onChange={(e) => setMaxEce(Number(e.target.value) || 0.08)} />
          </div>
          <div className="field">
            <label htmlFor="gate-para">Max Paraphrase Shift</label>
            <input id="gate-para" type="number" min={0.01} max={0.5} step={0.01} value={maxParaShift} onChange={(e) => setMaxParaShift(Number(e.target.value) || 0.05)} />
          </div>
          <div className="field">
            <label htmlFor="gate-alpha">Conformal alpha</label>
            <input id="gate-alpha" type="number" min={0.01} max={0.5} step={0.05} value={alpha} onChange={(e) => setAlpha(Number(e.target.value) || 0.10)} />
          </div>
          <div className="field" style={{ justifyContent: "flex-end" }}>
            <label className="check">
              <input type="checkbox" checked={calibratedDeclared} onChange={(e) => setCalibratedDeclared(e.target.checked)} />
              <span>Model declared calibrated (`calibrated_declared`)</span>
            </label>
          </div>
        </div>
      </section>

      {err ? <ErrorState error={err} onRetry={evaluateGates} what="behavioral validation gates" /> : null}

      {report ? (
        <div className="stack">
          <div className="tiles">
            <StatTile label="Release Decision" value={report.release_decision} sub={report.schema_version} />
            <StatTile label="Passed Gates" value={fmtInt(report.passed_gates)} sub="Met strict thresholds" />
            <StatTile label="Failed Gates" value={fmtInt(report.failed_gates)} sub={report.failed_gates === 0 ? "Ready for promotion" : "Release blocked"} />
            <StatTile label="Not Applicable" value={fmtInt(report.not_applicable_gates)} sub="Require all gates active" />
          </div>

          <section className="card stack" aria-labelledby="gates-tbl-h">
            <div className="card-head">
              <h2 id="gates-tbl-h">Gate-by-gate audit report</h2>
              <Badge tone={report.release_decision === "APPROVED" ? "good" : "crit"}>
                {report.release_decision}
              </Badge>
            </div>
            <div className="table-wrap">
              <table>
                <caption>Automated Phase 4 pre-publish gate evaluations.</caption>
                <thead>
                  <tr>
                    <th>Gate</th>
                    <th>Status</th>
                    <th>Metrics</th>
                    <th>Failure Reasons</th>
                  </tr>
                </thead>
                <tbody>
                  {report.gates.map((g) => (
                    <tr key={g.gate_id}>
                      <th>
                        <code>{g.gate_id}</code>
                        <div className="small muted">{g.title}</div>
                      </th>
                      <td>
                        <Badge tone={g.status === "PASS" ? "good" : g.status === "FAIL" ? "crit" : "neutral"}>
                          {g.status}
                        </Badge>
                      </td>
                      <td className="small"><code>{JSON.stringify(g.metrics)}</code></td>
                      <td className="small">{g.reasons.length ? g.reasons.join("; ") : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      ) : null}
    </div>
  );
}

export function ProjectScorecardPanel({ populationId }: { populationId: string | null }) {
  const scKey = `v2:project-scorecard:${populationId ?? "default"}`;
  const scorecardQuery = useApi(scKey, (signal) =>
    v2<ProjectConfidenceScorecardResponse>(
      `/validation/project-scorecard${populationId ? `?population_id=${encodeURIComponent(populationId)}` : ""}`,
      { signal },
    ),
  );
  const preregQuery = useApi("v2:preregister:list", (signal) =>
    v2<ProspectiveForecastListResponse>("/validation/preregister", { signal }),
  );

  const [domain, setDomain] = useState<"demographics" | "university_placement" | "university_retention" | "survey">("demographics");
  const [asOfYear, setAsOfYear] = useState(2025);
  const [targetYear, setTargetYear] = useState(2026);
  const [metricName, setMetricName] = useState("national_total_population");
  const [pointEst, setPointEst] = useState(86500000);
  const [lowerEst, setLowerEst] = useState(86100000);
  const [upperEst, setUpperEst] = useState(86900000);
  const [hypothesis, setHypothesis] = useState("Cohort-component baseline ex-ante national population commitment");
  const [submitting, setSubmitting] = useState(false);
  const [preregErr, setPreregErr] = useState<ApiError | null>(null);
  const [lastCreated, setLastCreated] = useState<ProspectiveForecastRecord | null>(null);

  const [scoreRecordId, setScoreRecordId] = useState("");
  const [observedVal, setObservedVal] = useState(86520000);
  const [scoringBusy, setScoringBusy] = useState(false);

  const registerForecast = async () => {
    setSubmitting(true);
    setPreregErr(null);
    try {
      const rec = await v2<ProspectiveForecastRecord>("/validation/preregister", {
        method: "POST",
        body: {
          domain,
          as_of_year: asOfYear,
          target_year: targetYear,
          model_id: "cohort_component_conformal_v1",
          model_version: "1.0",
          hypothesis,
          metrics: [
            {
              metric_name: metricName.trim() || "forecast_metric",
              entity_id: "national",
              point: pointEst,
              lower: lowerEst,
              upper: upperEst,
              alpha: 0.10,
            },
          ],
        },
      });
      setLastCreated(rec);
      setScoreRecordId(rec.record_id);
      scorecardQuery.reload();
      preregQuery.reload();
    } catch (e) {
      setPreregErr(toApiError(e));
    } finally {
      setSubmitting(false);
    }
  };

  const scoreSelectedForecast = async () => {
    if (!scoreRecordId) return;
    setScoringBusy(true);
    setPreregErr(null);
    try {
      await v2<ProspectiveForecastRecord>(`/validation/preregister/${encodeURIComponent(scoreRecordId)}/score`, {
        method: "POST",
        body: {
          actuals: { [`${metricName}::national`]: observedVal },
          actuals_source: "manual_verified_release",
        },
      });
      scorecardQuery.reload();
      preregQuery.reload();
    } catch (e) {
      setPreregErr(toApiError(e));
    } finally {
      setScoringBusy(false);
    }
  };

  if (scorecardQuery.error) {
    return <ErrorState error={scorecardQuery.error} onRetry={scorecardQuery.reload} what="project confidence scorecard" />;
  }
  if (!scorecardQuery.data) {
    return <Loading what="project confidence scorecard" />;
  }

  const sc = scorecardQuery.data;
  const tierTone = sc.overall_confidence_tier === "CALIBRATED_EMPIRICAL" ? "good" : sc.overall_confidence_tier === "PARTIAL_CALIBRATED" ? "warn" : "crit";

  return (
    <div className="stack">
      <Notice tone="warn" title={`Honest Confidence Tier: ${sc.overall_confidence_tier}`}>
        {sc.honest_disclosure}
      </Notice>

      <div className="tiles">
        <StatTile label="Confidence Tier" value={sc.overall_confidence_tier} sub={`Behavioral Truth: ${sc.behavioral_ground_truth_status}`} />
        <StatTile label="Structural Integrity" value={fmtPct(sc.structural_integrity_score, 1)} sub="Pipelines, TÜİK ingestion, Conformal & Gates" />
        <StatTile label="Empirical Validation" value={fmtPct(sc.empirical_external_validation_score, 1)} sub="External survey / transcript ground truth" />
        <StatTile label="Overall Readiness" value={fmtPct(sc.overall_readiness_score, 1)} sub={`${preregQuery.data?.total ?? 0} pre-registered forecast(s)`} />
      </div>

      <section className="card stack" aria-labelledby="pillars-h">
        <div className="card-head">
          <h2 id="pillars-h">Five Empirical Validation Pillars</h2>
          <Badge tone={tierTone}>{sc.overall_confidence_tier}</Badge>
        </div>
        <div className="table-wrap">
          <table>
            <caption>Transparent pillar decomposition — unverified human/panel ground truth cannot be hidden behind structural checks.</caption>
            <thead>
              <tr>
                <th>Pillar</th>
                <th>Status</th>
                <th className="num">Score</th>
                <th>Identified Empirical Gaps</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(sc.pillars).map(([key, pillar]) => (
                <tr key={key}>
                  <th>{pillar.title}</th>
                  <td>
                    <Badge tone={pillar.status.includes("STRONG") || pillar.status.includes("VALIDATED") || pillar.status.includes("VERIFIED") ? "good" : pillar.status.includes("UNAVAILABLE") || pillar.status.includes("FAILURE") ? "crit" : "warn"}>
                      {pillar.status}
                    </Badge>
                  </td>
                  <td className="num">{fmtPct(pillar.score, 1)}</td>
                  <td className="small">{pillar.gaps.length ? pillar.gaps.join(" · ") : "None"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {sc.blocking_criteria_for_empirical_tier.length > 0 ? (
          <div className="stack" style={{ gap: 4 }}>
            <strong className="small">Blocking Criteria Required for CALIBRATED_EMPIRICAL:</strong>
            <ul className="small muted" style={{ margin: 0, paddingLeft: 18 }}>
              {sc.blocking_criteria_for_empirical_tier.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        ) : null}
      </section>

      <section className="card stack" aria-labelledby="prereg-h">
        <div className="card-head">
          <h2 id="prereg-h">SHA-256 Prospective Pre-Registration Forecast Ledger</h2>
          <Badge tone={preregQuery.data?.integrity_verified_all !== false ? "good" : "crit"}>
            integrity_verified_all: {String(preregQuery.data?.integrity_verified_all ?? true)}
          </Badge>
        </div>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="prereg-domain">Domain</label>
            <select id="prereg-domain" value={domain} onChange={(e) => setDomain(e.target.value as typeof domain)}>
              <option value="demographics">demographics</option>
              <option value="university_placement">university_placement</option>
              <option value="university_retention">university_retention</option>
              <option value="survey">survey</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="prereg-asof">As-of year</label>
            <input id="prereg-asof" type="number" value={asOfYear} onChange={(e) => setAsOfYear(Number(e.target.value) || 2025)} />
          </div>
          <div className="field">
            <label htmlFor="prereg-target">Target release year</label>
            <input id="prereg-target" type="number" value={targetYear} onChange={(e) => setTargetYear(Number(e.target.value) || 2026)} />
          </div>
          <div className="field">
            <label htmlFor="prereg-metric">Metric name</label>
            <input id="prereg-metric" type="text" value={metricName} onChange={(e) => setMetricName(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="prereg-point">Point forecast</label>
            <input id="prereg-point" type="number" step="any" value={pointEst} onChange={(e) => setPointEst(Number(e.target.value) || 0)} />
          </div>
          <div className="field">
            <label htmlFor="prereg-lo">Conformal lower (90%)</label>
            <input id="prereg-lo" type="number" step="any" value={lowerEst} onChange={(e) => setLowerEst(Number(e.target.value) || 0)} />
          </div>
          <div className="field">
            <label htmlFor="prereg-hi">Conformal upper (90%)</label>
            <input id="prereg-hi" type="number" step="any" value={upperEst} onChange={(e) => setUpperEst(Number(e.target.value) || 0)} />
          </div>
          <div className="field">
            <label htmlFor="prereg-hyp">Hypothesis / model note</label>
            <input id="prereg-hyp" type="text" value={hypothesis} onChange={(e) => setHypothesis(e.target.value)} />
          </div>
        </div>
        <div className="row" style={{ gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <button type="button" className="button primary" onClick={registerForecast} disabled={submitting}>
            {submitting ? "Hashing & Committing…" : "Register SHA-256 Forecast"}
          </button>
          {scoreRecordId ? (
            <>
              <input
                aria-label="Observed actual value for scoring"
                type="number"
                step="any"
                value={observedVal}
                onChange={(e) => setObservedVal(Number(e.target.value) || 0)}
                style={{ width: 150 }}
              />
              <button type="button" className="button" onClick={scoreSelectedForecast} disabled={scoringBusy}>
                {scoringBusy ? "Scoring…" : `Score ${scoreRecordId}`}
              </button>
            </>
          ) : null}
        </div>
        {preregErr ? <ErrorState error={preregErr} onRetry={registerForecast} what="forecast pre-registration" /> : null}
        {lastCreated ? (
          <p className="small muted" style={{ margin: 0 }}>
            Committed <code>{lastCreated.record_id}</code> · SHA-256: <code>{lastCreated.commitment_sha256.slice(0, 16)}…</code>
          </p>
        ) : null}
        {preregQuery.data && preregQuery.data.items.length > 0 ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Record ID</th>
                  <th>Domain</th>
                  <th>Window</th>
                  <th>Status</th>
                  <th>Hash Integrity</th>
                  <th className="num">MAE</th>
                  <th className="num">PICP</th>
                </tr>
              </thead>
              <tbody>
                {preregQuery.data.items.slice(0, 10).map((it) => (
                  <tr key={it.record_id}>
                    <th><code>{it.record_id}</code></th>
                    <td>{it.domain}</td>
                    <td>{it.as_of_year} → {it.target_year}</td>
                    <td><Badge tone={it.status === "scored" ? "good" : "info"}>{it.status}</Badge></td>
                    <td><Badge tone={it.integrity_verified ? "good" : "crit"}>{it.integrity_verified ? "verified" : "tampered"}</Badge></td>
                    <td className="num">{it.scoring ? fmtDecimal(it.scoring.mae, 2) : "–"}</td>
                    <td className="num">{it.scoring?.picp !== null && it.scoring?.picp !== undefined ? fmtPct(it.scoring.picp, 1) : "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>
    </div>
  );
}
