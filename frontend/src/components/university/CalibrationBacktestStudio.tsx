"use client";

import { useState } from "react";
import { toApiError, type ApiError } from "@/lib/api/client";
import {
  v2,
  type PreferenceModelConfig,
  type UniversityBacktestResponse,
  type UniversityCalibrateResponse,
  type UniversityRegistryStatus,
  type UniversityRetentionBacktestResponse,
} from "@/lib/api/v2";
import { fmtDecimal, fmtInt, fmtPct } from "@/lib/format";
import { Notice } from "@/components/Notices";
import { ErrorState } from "@/components/States";
import { StatTile } from "@/components/StatTile";
import { Badge } from "@/components/StatusBadge";

type Props = {
  regStatus: UniversityRegistryStatus | null;
  populationId: string | null;
};

function parseYearsCsv(raw: string): number[] {
  return raw
    .split(",")
    .map((s) => Number(s.trim()))
    .filter((n) => Number.isInteger(n) && n >= 2000 && n <= 2100);
}

export function CalibrationBacktestStudio({ regStatus, populationId }: Props) {
  const snapshots = regStatus?.snapshots ?? [];
  const [snapshotId, setSnapshotId] = useState<string>(() => snapshots[0]?.snapshot_id ?? "");
  const effectiveSnapshot = snapshotId || snapshots[0]?.snapshot_id || "";

  const [trainYearsRaw, setTrainYearsRaw] = useState("2019, 2020, 2022, 2023");
  const [calibrationYear, setCalibrationYear] = useState(2024);
  const [testYear, setTestYear] = useState(2025);
  const [alpha, setAlpha] = useState(0.10);
  const [cohortSize, setCohortSize] = useState(240);
  const [maxEvals, setMaxEvals] = useState(32);
  const [useOdFlows, setUseOdFlows] = useState(true);
  const [candidateV2RunId, setCandidateV2RunId] = useState("");
  const [candidateV2Method, setCandidateV2Method] = useState<"method_a" | "method_b">("method_a");
  const [preferenceMode, setPreferenceMode] = useState<"regenerate_preference_model" | "fixed_list">(
    "regenerate_preference_model",
  );

  const [calibrating, setCalibrating] = useState(false);
  const [calErr, setCalErr] = useState<ApiError | null>(null);
  const [calRes, setCalRes] = useState<UniversityCalibrateResponse | null>(null);
  const [calibratedCfg, setCalibratedCfg] = useState<PreferenceModelConfig | null>(null);

  const [backtesting, setBacktesting] = useState(false);
  const [btErr, setBtErr] = useState<ApiError | null>(null);
  const [btRes, setBtRes] = useState<UniversityBacktestResponse | null>(null);

  const [retBacktesting, setRetBacktesting] = useState(false);
  const [retErr, setRetErr] = useState<ApiError | null>(null);
  const [retRes, setRetRes] = useState<UniversityRetentionBacktestResponse | null>(null);

  const runRetentionBacktest = async () => {
    setRetBacktesting(true);
    setRetErr(null);
    try {
      const res = await v2<UniversityRetentionBacktestResponse>("/university/retention/backtest", {
        method: "POST",
        body: {
          snapshot_id: effectiveSnapshot || null,
          cohort_size: Math.min(80, cohortSize),
          semester_count: 3,
          alpha,
          seed: 42,
        },
      });
      setRetRes(res);
    } catch (e) {
      setRetErr(toApiError(e));
    } finally {
      setRetBacktesting(false);
    }
  };

  const runCalibration = async () => {
    if (!effectiveSnapshot) return;
    setCalibrating(true);
    setCalErr(null);
    try {
      const years = parseYearsCsv(trainYearsRaw);
      const res = await v2<UniversityCalibrateResponse>("/university/calibrate", {
        method: "POST",
        body: {
          snapshot_id: effectiveSnapshot,
          train_years: years.length > 0 ? years : [2019, 2020, 2022, 2023],
          cohort_size: cohortSize,
          seed: 42,
          population_id: populationId,
          candidate_v2_run_id: candidateV2RunId.trim() || null,
          candidate_v2_method: candidateV2Method,
          preference_mode: preferenceMode,
          use_ankara_od_flows: useOdFlows,
          max_evals: maxEvals,
        },
      });
      setCalRes(res);
      setCalibratedCfg(res.calibrated_config);
    } catch (e) {
      setCalErr(toApiError(e));
    } finally {
      setCalibrating(false);
    }
  };

  const runBacktest = async () => {
    if (!effectiveSnapshot) return;
    setBacktesting(true);
    setBtErr(null);
    try {
      const years = parseYearsCsv(trainYearsRaw);
      const res = await v2<UniversityBacktestResponse>("/university/backtest", {
        method: "POST",
        body: {
          snapshot_id: effectiveSnapshot,
          train_years: years.length > 0 ? years : [2019, 2020, 2022, 2023],
          calibration_year: calibrationYear,
          test_year: testYear,
          cohort_size: cohortSize,
          seed: 42,
          alpha,
          population_id: populationId,
          candidate_v2_run_id: candidateV2RunId.trim() || null,
          candidate_v2_method: candidateV2Method,
          preference_mode: preferenceMode,
          use_ankara_od_flows: useOdFlows,
          calibrate_if_missing: true,
          max_evals: maxEvals,
          preference_config: calibratedCfg,
        },
      });
      setBtRes(res);
    } catch (e) {
      setBtErr(toApiError(e));
    } finally {
      setBacktesting(false);
    }
  };

  if (snapshots.length === 0) {
    return (
      <Notice tone="warn" title="No SQLite university snapshot available">
        SMM historical calibration and 2024 &rarr; 2025 conformal backtesting require an imported multi-year ÖSYM SQLite snapshot. Import an Ankara/ÖSYM workbook first to run historical calibration.
      </Notice>
    );
  }

  return (
    <div className="stack">
      <Notice tone="info" title="Phase 2: Ex-Ante SMM Calibration & Split Conformal Placement Backtest">
        Fits utility coefficients strictly on training years (&le; {calibrationYear - 1}) via Powell Simulated Method of Moments, calibrates Split Conformal prediction intervals on {calibrationYear} residuals, and scores out-of-time {testYear} predictions without future rank/tuition/CDF leakage.
      </Notice>

      <section className="card stack" aria-labelledby="uni-cal-ctrl-h">
        <div className="card-head">
          <h2 id="uni-cal-ctrl-h">Temporal calibration &amp; backtest controls</h2>
          <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
            <button type="button" className="button" onClick={runCalibration} disabled={calibrating || backtesting}>
              {calibrating ? "Calibrating SMM…" : "1. Calibrate SMM Parameters"}
            </button>
            <button type="button" className="button primary" onClick={runBacktest} disabled={backtesting || calibrating || retBacktesting}>
              {backtesting ? "Running 2024 → 2025 Backtest…" : `2. Run ${calibrationYear} → ${testYear} Conformal Backtest`}
            </button>
            <button type="button" className="button" onClick={runRetentionBacktest} disabled={retBacktesting || backtesting}>
              {retBacktesting ? "Calibrating Retention SMM…" : "3. Retention SMM & Conformal Backtest"}
            </button>
          </div>
        </div>

        <div className="form-grid">
          <div className="field">
            <label htmlFor="ucal-snapshot">University SQLite snapshot</label>
            <select id="ucal-snapshot" value={effectiveSnapshot} onChange={(e) => setSnapshotId(e.target.value)}>
              {snapshots.map((s) => (
                <option key={s.snapshot_id} value={s.snapshot_id}>
                  {s.source_filename} ({s.counts.programs} programs)
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="ucal-train-years">SMM training years (comma-separated)</label>
            <input id="ucal-train-years" type="text" value={trainYearsRaw} onChange={(e) => setTrainYearsRaw(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="ucal-cal-year">Conformal calibration year</label>
            <input id="ucal-cal-year" type="number" min={2019} max={2029} value={calibrationYear} onChange={(e) => setCalibrationYear(Number(e.target.value) || 2024)} />
          </div>
          <div className="field">
            <label htmlFor="ucal-test-year">Held-out test year</label>
            <input id="ucal-test-year" type="number" min={2020} max={2030} value={testYear} onChange={(e) => setTestYear(Number(e.target.value) || 2025)} />
          </div>
          <div className="field">
            <label htmlFor="ucal-alpha">Conformal alpha</label>
            <input id="ucal-alpha" type="number" min={0.01} max={0.5} step={0.05} value={alpha} onChange={(e) => setAlpha(Number(e.target.value) || 0.10)} />
          </div>
          <div className="field">
            <label htmlFor="ucal-cohort">Cohort size</label>
            <input id="ucal-cohort" type="number" min={20} max={5000} step={20} value={cohortSize} onChange={(e) => setCohortSize(Math.max(20, Number(e.target.value) || 240))} />
          </div>
          <div className="field">
            <label htmlFor="ucal-evals">Max SMM evaluations</label>
            <input id="ucal-evals" type="number" min={5} max={300} value={maxEvals} onChange={(e) => setMaxEvals(Math.max(5, Number(e.target.value) || 32))} />
          </div>
          <div className="field">
            <label htmlFor="ucal-cv2-run">Candidate V2 run ID (optional)</label>
            <input id="ucal-cv2-run" type="text" placeholder="Leave blank for cohort_synth" value={candidateV2RunId} onChange={(e) => setCandidateV2RunId(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="ucal-cv2-method">Candidate V2 preference method</label>
            <select id="ucal-cv2-method" value={candidateV2Method} onChange={(e) => setCandidateV2Method(e.target.value as "method_a" | "method_b")} disabled={!candidateV2RunId.trim()}>
              <option value="method_a">Method A (MAUT)</option>
              <option value="method_b">Method B (Shortlist / LLM)</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="ucal-pref-mode">Evaluated preference rule</label>
            <select
              id="ucal-pref-mode"
              value={preferenceMode}
              onChange={(e) => setPreferenceMode(e.target.value as "regenerate_preference_model" | "fixed_list")}
            >
              <option value="regenerate_preference_model">Regenerated Behavioral Logit (Aggregate SMM)</option>
              <option value="fixed_list">Fixed Submitted Lists (No Regeneration)</option>
            </select>
          </div>
          <div className="field" style={{ justifyContent: "flex-end" }}>
            <label className="check">
              <input type="checkbox" checked={useOdFlows} onChange={(e) => setUseOdFlows(e.target.checked)} />
              <span>Condition geographic origins on YÖK Ankara OD flows</span>
            </label>
          </div>
        </div>
      </section>

      {calErr ? <ErrorState error={calErr} onRetry={runCalibration} what="SMM calibration" /> : null}
      {btErr ? <ErrorState error={btErr} onRetry={runBacktest} what="university backtest" /> : null}

      {calRes ? (
        <section className="card stack" aria-labelledby="smm-res-h">
          <div className="card-head">
            <h2 id="smm-res-h">SMM Calibration Results</h2>
            <Badge tone="good">coefficients_calibrated: {String(calRes.calibrated_config.coefficients_calibrated)}</Badge>
          </div>
          <div className="tiles">
            <StatTile label="Initial SMM Loss" value={calRes.smm_diagnostics.initial_loss.toFixed(5)} sub={`${calRes.smm_diagnostics.n_evaluations} solver evals`} />
            <StatTile label="Final SMM Loss" value={calRes.smm_diagnostics.final_loss.toFixed(5)} sub={`Reduced by ${calRes.smm_diagnostics.loss_reduction_pct.toFixed(2)}%`} />
            <StatTile label="Estimated beta_rank" value={fmtDecimal(calRes.parameter_estimates.beta_rank, 3)} sub={`Curvature pseudo-SE ±${fmtDecimal(calRes.parameter_se.beta_rank, 3)}`} />
            <StatTile label="Estimated beta_home" value={fmtDecimal(calRes.parameter_estimates.beta_home, 3)} sub={`Curvature pseudo-SE ±${fmtDecimal(calRes.parameter_se.beta_home, 3)}`} />
          </div>
        </section>
      ) : null}

      {btRes ? (
        <section className="card stack" aria-labelledby="bt-res-h">
          <div className="card-head">
            <h2 id="bt-res-h">Ex-Ante {btRes.temporal_protocol.test_year} Placement Backtest</h2>
            <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
              <Badge tone="good">as_of_year: {btRes.temporal_protocol.test_as_of_year}</Badge>
              <Badge tone={btRes.temporal_protocol.future_leakage_prevented ? "good" : "warn"}>
                future_leakage_prevented: {String(btRes.temporal_protocol.future_leakage_prevented)}
              </Badge>
              <Badge tone="info">
                mode: {btRes.model_identity?.preference_mode ?? "regenerate_preference_model"}
              </Badge>
              {btRes.model_identity?.test_consumed_preferences_sha256 ? (
                <Badge tone="neutral">
                  lists sha256: {btRes.model_identity.test_consumed_preferences_sha256.slice(0, 10)}
                </Badge>
              ) : null}
              <Badge tone={btRes.preference_model.coefficients_calibrated ? "good" : "warn"}>
                coefficients_calibrated: {String(btRes.preference_model.coefficients_calibrated)}
              </Badge>
            </div>
          </div>

          <div className="tiles">
            <StatTile
              label="Fill-Rate Conformal PICP"
              value={btRes.test_metrics.fill_rate.conformal ? fmtPct(btRes.test_metrics.fill_rate.conformal.picp, 1) : "–"}
              sub={`MAE ${btRes.test_metrics.fill_rate.mae !== null ? btRes.test_metrics.fill_rate.mae.toFixed(4) : "–"} · Pearson r=${btRes.test_metrics.fill_rate.pearson_r?.toFixed(3) ?? "–"}`}
            />
            <StatTile
              label="Rank Conformal PICP"
              value={btRes.test_metrics.cutoff_rank.conformal ? fmtPct(btRes.test_metrics.cutoff_rank.conformal.picp, 1) : "–"}
              sub={`log10 MAE ${btRes.test_metrics.cutoff_rank.log10_mae !== null ? btRes.test_metrics.cutoff_rank.log10_mae.toFixed(4) : "–"} · Spearman r=${btRes.test_metrics.cutoff_rank.spearman_r?.toFixed(3) ?? "–"}`}
            />
            <StatTile label="Matched Programs" value={fmtInt(btRes.test_metrics.matched_programs)} sub={`${fmtInt(btRes.test_metrics.ranked_programs)} with official ranks`} />
            {btRes.test_metrics.naive_baselines ? (
              <StatTile
                label="Uncalibrated Preset Fill MAE"
                value={btRes.test_metrics.naive_baselines.uncalibrated_medium_preset.fill_rate_mae?.toFixed(4) ?? "–"}
                sub={`LOCF (${btRes.test_metrics.naive_baselines.prior_year_persistence.source_year}): ${btRes.test_metrics.naive_baselines.prior_year_persistence.fill_rate_mae?.toFixed(4) ?? "–"} · SMM beats/ties uncal: ${String(btRes.test_metrics.beats_baselines?.beats_or_ties_uncalibrated_loss ?? "–")}`}
              />
            ) : null}
          </div>

          <div className="table-wrap">
            <table>
              <caption>
                Held-out {btRes.temporal_protocol.test_year} program forecasts with Split Conformal uncertainty bounds (exporting all{" "}
                {fmtInt(btRes.program_forecasts_total ?? btRes.program_forecasts.length)} matched programs; showing first 25 below).
              </caption>
              <thead>
                <tr>
                  <th>Program ID</th>
                  <th>Track</th>
                  <th className="num">Pred Fill</th>
                  <th className="num">Actual Fill</th>
                  <th>Fill 90% Interval</th>
                  <th className="num">Pred Rank</th>
                  <th className="num">Actual Rank</th>
                  <th>Rank Conformal Interval</th>
                </tr>
              </thead>
              <tbody>
                {btRes.program_forecasts.slice(0, 25).map((row) => (
                  <tr key={row.program_id}>
                    <th><code>{row.program_id}</code></th>
                    <td>{row.score_type}</td>
                    <td className="num">{fmtPct(row.predicted_fill_rate, 1)}</td>
                    <td className="num">{fmtPct(row.actual_fill_rate, 1)}</td>
                    <td>
                      {row.fill_rate_interval ? (
                        <span className="small">
                          [{fmtPct(row.fill_rate_interval.lower, 1)}, {fmtPct(row.fill_rate_interval.upper, 1)}]{" "}
                          <Badge tone={row.fill_rate_interval.covered ? "good" : "crit"}>{row.fill_rate_interval.covered ? "in" : "out"}</Badge>
                        </span>
                      ) : "–"}
                    </td>
                    <td className="num">{row.predicted_national_rank !== null ? fmtInt(row.predicted_national_rank) : "–"}</td>
                    <td className="num">{row.actual_success_rank !== null ? fmtInt(row.actual_success_rank) : "–"}</td>
                    <td>
                      {row.rank_interval ? (
                        <span className="small">
                          [{fmtInt(row.rank_interval.lower_rank)}, {fmtInt(row.rank_interval.upper_rank)}]{" "}
                          {row.rank_interval.covered !== null ? (
                            <Badge tone={row.rank_interval.covered ? "good" : "crit"}>{row.rank_interval.covered ? "in" : "out"}</Badge>
                          ) : null}
                        </span>
                      ) : "–"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {btRes.university_summary && btRes.university_summary.length > 0 ? (
            <div className="table-wrap">
              <table>
                <caption>Historical Validation Studio: University-level predicted vs. actual fill rates ({btRes.temporal_protocol.test_year}).</caption>
                <thead>
                  <tr>
                    <th>University</th>
                    <th className="num">Programs</th>
                    <th className="num">Mean Pred Fill</th>
                    <th className="num">Mean Actual Fill</th>
                    <th className="num">Fill MAE</th>
                    <th className="num">Conformal PICP</th>
                  </tr>
                </thead>
                <tbody>
                  {btRes.university_summary.map((u) => (
                    <tr key={u.university_name}>
                      <th>{u.university_name}</th>
                      <td className="num">{fmtInt(u.program_count)}</td>
                      <td className="num">{fmtPct(u.mean_predicted_fill_rate, 1)}</td>
                      <td className="num">{fmtPct(u.mean_actual_fill_rate, 1)}</td>
                      <td className="num">{u.fill_rate_mae.toFixed(4)}</td>
                      <td className="num">{u.conformal_picp !== null ? fmtPct(u.conformal_picp, 1) : "–"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}

          {btRes.not_evaluable_metrics && btRes.not_evaluable_metrics.length > 0 ? (
            <div className="stack" style={{ gap: 6 }}>
              <h3 style={{ margin: 0, fontSize: "0.95rem" }}>Metrics Marked <code>not_evaluable</code></h3>
              {btRes.not_evaluable_metrics.map((m) => (
                <div key={m.metric_id} className="notice">
                  <Badge tone="neutral">{m.status}</Badge> <code>{m.metric_id}</code> — <span className="small muted">{m.reason}</span>
                </div>
              ))}
            </div>
          ) : null}
        </section>
      ) : null}

      {retErr ? <ErrorState error={retErr} onRetry={runRetentionBacktest} what="retention conformal backtest" /> : null}
      {retRes ? (
        <section className="card stack" aria-labelledby="ret-bt-h">
          <div className="card-head">
            <h2 id="ret-bt-h">Multi-Semester Retention SMM &amp; Split Conformal Backtest</h2>
            <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
              <Badge tone="good">coefficients_calibrated: {String(retRes.coefficients_calibrated)}</Badge>
              <Badge tone={retRes.empirical_panel_grounded ? "good" : "warn"}>
                basis: {retRes.calibration_basis}
              </Badge>
            </div>
          </div>
          <Notice tone="info" title="Calibration Provenance">
            {retRes.disclosure}
          </Notice>
          <div className="tiles">
            <StatTile
              label="Retention Conformal PICP"
              value={fmtPct(retRes.conformal.retention_rate.diagnostics.picp, 1)}
              sub={`MAE ${(retRes.conformal.retention_rate.mae * 100).toFixed(2)} pp · MPIW ${(retRes.conformal.retention_rate.diagnostics.mpiw * 100).toFixed(2)} pp`}
            />
            <StatTile
              label="Dropout Conformal PICP"
              value={fmtPct(retRes.conformal.dropout_rate.diagnostics.picp, 1)}
              sub={`MAE ${(retRes.conformal.dropout_rate.mae * 100).toFixed(2)} pp`}
            />
            <StatTile
              label="Stop-Out Conformal PICP"
              value={fmtPct(retRes.conformal.stop_out_rate.diagnostics.picp, 1)}
              sub={`MAE ${(retRes.conformal.stop_out_rate.mae * 100).toFixed(2)} pp`}
            />
            <StatTile
              label="SMM Loss Reduction"
              value={`${retRes.calibration_summary.smm_diagnostics.loss_reduction_pct.toFixed(1)}%`}
              sub={`${retRes.calibration_summary.smm_diagnostics.initial_loss.toFixed(5)} → ${retRes.calibration_summary.smm_diagnostics.final_loss.toFixed(5)}`}
            />
          </div>
        </section>
      ) : null}
    </div>
  );
}
