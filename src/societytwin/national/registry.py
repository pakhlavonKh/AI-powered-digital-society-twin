"""Registry tables for national cohorts, experiments, plans, runs, responses and the response cache.

Shares the SQLite connection handling of ``societytwin.registry`` (migration 2). JSON payloads are
written once and never rewritten, except run state and summaries, which move forward only.
"""

from __future__ import annotations

import json

from societytwin.common import utc_now
from societytwin.registry.db import transaction
from societytwin.registry.store import Registry

RUN_TERMINAL = {"completed", "completed_with_errors", "failed", "budget_stopped"}


class NationalRegistry:
    def __init__(self, registry: Registry):
        self.registry = registry

    @property
    def conn(self):
        return self.registry.conn

    # cohorts --------------------------------------------------------------
    def insert_cohort(self, cohort: dict) -> None:
        with transaction(self.conn):
            self.conn.execute("INSERT INTO national_cohorts VALUES (?, ?, ?, ?, ?, ?)",
                              (cohort["cohort_id"], cohort["population_id"], cohort["name"], json.dumps(cohort, ensure_ascii=False),
                               cohort["definition_hash"], cohort["created_at"]))

    def cohorts(self) -> list[dict]:
        return [json.loads(r["definition_json"]) for r in
                self.conn.execute("SELECT definition_json FROM national_cohorts ORDER BY created_at DESC, cohort_id")]

    def cohort(self, cohort_id: str) -> dict | None:
        row = self.conn.execute("SELECT definition_json FROM national_cohorts WHERE cohort_id = ?", (cohort_id,)).fetchone()
        return json.loads(row["definition_json"]) if row else None

    def sample_by_config(self, cohort_id: str, config_hash: str) -> dict | None:
        row = self.conn.execute("SELECT sample_json FROM national_cohort_samples WHERE cohort_id = ? AND config_hash = ?",
                                (cohort_id, config_hash)).fetchone()
        return json.loads(row["sample_json"]) if row else None

    def insert_sample(self, sample: dict) -> dict:
        with transaction(self.conn):
            existing = self.conn.execute("SELECT sample_json FROM national_cohort_samples WHERE cohort_id = ? AND config_hash = ?",
                                         (sample["cohort_id"], sample["config_hash"])).fetchone()
            if existing:
                return json.loads(existing["sample_json"])
            self.conn.execute("INSERT INTO national_cohort_samples VALUES (?, ?, ?, ?, ?)",
                              (sample["sample_id"], sample["cohort_id"], sample["config_hash"], json.dumps(sample, ensure_ascii=False),
                               sample["created_at"]))
        return sample

    def sample(self, sample_id: str) -> dict | None:
        row = self.conn.execute("SELECT sample_json FROM national_cohort_samples WHERE sample_id = ?", (sample_id,)).fetchone()
        return json.loads(row["sample_json"]) if row else None

    def samples_for(self, cohort_id: str) -> list[dict]:
        return [json.loads(r["sample_json"]) for r in self.conn.execute(
            "SELECT sample_json FROM national_cohort_samples WHERE cohort_id = ? ORDER BY created_at DESC", (cohort_id,))]

    # experiments ------------------------------------------------------------
    def insert_experiment(self, exp: dict) -> None:
        with transaction(self.conn):
            self.conn.execute("INSERT INTO national_experiments VALUES (?, ?, ?, ?)",
                              (exp["experiment_id"], json.dumps(exp, ensure_ascii=False), exp["definition_hash"], exp["created_at"]))

    def experiments(self) -> list[dict]:
        return [json.loads(r["definition_json"]) for r in
                self.conn.execute("SELECT definition_json FROM national_experiments ORDER BY created_at DESC, experiment_id")]

    def experiment(self, experiment_id: str) -> dict | None:
        row = self.conn.execute("SELECT definition_json FROM national_experiments WHERE experiment_id = ?", (experiment_id,)).fetchone()
        return json.loads(row["definition_json"]) if row else None

    def insert_plan(self, plan: dict) -> None:
        with transaction(self.conn):
            self.conn.execute("INSERT OR IGNORE INTO national_plans VALUES (?, ?, ?, ?)",
                              (plan["plan_hash"], plan["experiment_id"], json.dumps(plan, ensure_ascii=False), plan["created_at"]))

    def plan(self, plan_hash: str) -> dict | None:
        row = self.conn.execute("SELECT plan_json FROM national_plans WHERE plan_hash = ?", (plan_hash,)).fetchone()
        return json.loads(row["plan_json"]) if row else None

    def plans_for(self, experiment_id: str) -> list[dict]:
        return [json.loads(r["plan_json"]) for r in self.conn.execute(
            "SELECT plan_json FROM national_plans WHERE experiment_id = ? ORDER BY created_at DESC", (experiment_id,))]

    # runs -------------------------------------------------------------------
    def create_run(self, run: dict) -> tuple[dict, bool]:
        with transaction(self.conn):
            existing = self.conn.execute("SELECT * FROM national_runs WHERE idempotency_key = ?", (run["idempotency_key"],)).fetchone()
            if existing:
                return self._run_row(existing), False
            if run["kind"] == "execute":
                prior = self.conn.execute("SELECT run_id FROM national_runs WHERE plan_hash = ? AND kind = 'execute'",
                                          (run["plan_hash"],)).fetchone()
                if prior:
                    raise ValueError(f"This reviewed plan already ran as {prior['run_id']}; review a new plan to run again.")
            self.conn.execute(
                "INSERT INTO national_runs (run_id, experiment_id, plan_hash, kind, replay_of, idempotency_key, state, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'queued', ?)",
                (run["run_id"], run["experiment_id"], run["plan_hash"], run["kind"], run.get("replay_of"), run["idempotency_key"], utc_now()))
        return self.run(run["run_id"]), True

    def _run_row(self, row) -> dict:
        out = dict(row)
        out["summary"] = json.loads(out.pop("summary_json")) if out.get("summary_json") else None
        return out

    def run(self, run_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM national_runs WHERE run_id = ?", (run_id,)).fetchone()
        return self._run_row(row) if row else None

    def runs(self, experiment_id: str | None = None) -> list[dict]:
        if experiment_id:
            rows = self.conn.execute("SELECT * FROM national_runs WHERE experiment_id = ? ORDER BY created_at DESC", (experiment_id,))
        else:
            rows = self.conn.execute("SELECT * FROM national_runs ORDER BY created_at DESC")
        return [self._run_row(r) for r in rows]

    def claim_next(self, worker_id: str) -> dict | None:
        with transaction(self.conn):
            row = self.conn.execute("SELECT run_id FROM national_runs WHERE state = 'queued' ORDER BY created_at LIMIT 1").fetchone()
            if not row:
                return None
            self.conn.execute("UPDATE national_runs SET state = 'running', worker_id = ?, started_at = ? WHERE run_id = ? AND state = 'queued'",
                              (worker_id, utc_now(), row["run_id"]))
        return self.run(row["run_id"])

    def claim(self, run_id: str, worker_id: str) -> bool:
        with transaction(self.conn):
            cur = self.conn.execute("UPDATE national_runs SET state = 'running', worker_id = ?, started_at = ? "
                                    "WHERE run_id = ? AND state = 'queued'", (worker_id, utc_now(), run_id))
            return cur.rowcount == 1

    def finish(self, run_id: str, state: str, summary: dict | None, error_code: str | None = None, error_message: str | None = None) -> None:
        if state not in RUN_TERMINAL:
            raise ValueError(state)
        with transaction(self.conn):
            self.conn.execute("UPDATE national_runs SET state = ?, finished_at = ?, summary_json = ?, error_code = ?, error_message = ? "
                              "WHERE run_id = ? AND state = 'running'",
                              (state, utc_now(), json.dumps(summary, ensure_ascii=False) if summary is not None else None,
                               error_code, error_message, run_id))

    def recover_interrupted(self) -> list[str]:
        with transaction(self.conn):
            rows = [r["run_id"] for r in self.conn.execute("SELECT run_id FROM national_runs WHERE state = 'running'")]
            for run_id in rows:
                self.conn.execute("UPDATE national_runs SET state = 'failed', finished_at = ?, error_code = 'interrupted', "
                                  "error_message = 'The worker stopped while this run was in progress; it was not retried.' WHERE run_id = ?",
                                  (utc_now(), run_id))
        return rows

    def insert_responses(self, run_id: str, rows: list[dict]) -> None:
        with transaction(self.conn):
            self.conn.executemany("INSERT INTO national_responses (run_id, is_final, row_json) VALUES (?, ?, ?)",
                                  [(run_id, 1 if r.get("is_final") else 0, json.dumps(r, ensure_ascii=False)) for r in rows])

    def responses(self, run_id: str, final_only: bool = False) -> list[dict]:
        sql = "SELECT row_json FROM national_responses WHERE run_id = ?" + (" AND is_final = 1" if final_only else "") + " ORDER BY response_id"
        return [json.loads(r["row_json"]) for r in self.conn.execute(sql, (run_id,))]

    # response cache -----------------------------------------------------------
    def cache_get(self, key: str) -> dict | None:
        row = self.conn.execute("SELECT payload_json FROM response_cache WHERE cache_key = ?", (key,)).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def cache_put(self, key: str, payload: dict) -> None:
        with transaction(self.conn):
            self.conn.execute("INSERT OR IGNORE INTO response_cache VALUES (?, ?, ?)",
                              (key, json.dumps(payload, ensure_ascii=False), utc_now()))

    # university placement & policy runs (migration 3) ----------------------
    def insert_placement_run(self, record: dict) -> None:
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO university_placement_runs "
                "(run_id, scenario_id, population_id, request_hash, result_sha256, osym_verified, "
                "request_json, result_json, summary_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record["run_id"],
                    record.get("scenario_id"),
                    record.get("population_id"),
                    record["request_hash"],
                    record["result_sha256"],
                    1 if record.get("osym_verified") else 0,
                    json.dumps(record["request"], ensure_ascii=False),
                    json.dumps(record["result"], ensure_ascii=False),
                    json.dumps(record["summary"], ensure_ascii=False),
                    record["created_at"],
                ),
            )

    def _placement_row(self, row, *, include_payload: bool) -> dict:
        out = {
            "run_id": row["run_id"],
            "scenario_id": row["scenario_id"],
            "population_id": row["population_id"],
            "request_hash": row["request_hash"],
            "result_sha256": row["result_sha256"],
            "osym_verified": bool(row["osym_verified"]),
            "request": json.loads(row["request_json"]),
            "summary": json.loads(row["summary_json"]),
            "created_at": row["created_at"],
        }
        if include_payload:
            out["result"] = json.loads(row["result_json"])
        return out

    def placement_runs(self, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM university_placement_runs ORDER BY created_at DESC, run_id DESC LIMIT ?",
            (limit,),
        )
        return [self._placement_row(r, include_payload=False) for r in rows]

    def placement_run(self, run_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM university_placement_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        return self._placement_row(row, include_payload=True) if row else None

    def insert_university_run(self, record: dict) -> None:
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO university_policy_runs "
                "(run_id, scenario_id, placement_run_id, request_hash, result_sha256, osym_verified, "
                "coefficients_calibrated, request_json, result_json, comparison_json, summary_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record["run_id"],
                    record.get("scenario_id"),
                    record.get("placement_run_id"),
                    record["request_hash"],
                    record["result_sha256"],
                    1 if record.get("osym_verified") else 0,
                    1 if record.get("coefficients_calibrated") else 0,
                    json.dumps(record["request"], ensure_ascii=False),
                    json.dumps(record["result"], ensure_ascii=False),
                    json.dumps(record["comparison"], ensure_ascii=False) if record.get("comparison") is not None else None,
                    json.dumps(record["summary"], ensure_ascii=False),
                    record["created_at"],
                ),
            )

    def _university_row(self, row, *, include_payload: bool) -> dict:
        out = {
            "run_id": row["run_id"],
            "scenario_id": row["scenario_id"],
            "placement_run_id": row["placement_run_id"],
            "request_hash": row["request_hash"],
            "result_sha256": row["result_sha256"],
            "osym_verified": bool(row["osym_verified"]),
            "coefficients_calibrated": bool(row["coefficients_calibrated"]),
            "request": json.loads(row["request_json"]),
            "summary": json.loads(row["summary_json"]),
            "created_at": row["created_at"],
        }
        if include_payload:
            out["result"] = json.loads(row["result_json"])
            out["comparison"] = json.loads(row["comparison_json"]) if row["comparison_json"] else None
        return out

    def university_runs(self, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM university_policy_runs ORDER BY created_at DESC, run_id DESC LIMIT ?",
            (limit,),
        )
        return [self._university_row(r, include_payload=False) for r in rows]

    def university_run(self, run_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM university_policy_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        return self._university_row(row, include_payload=True) if row else None

    # university prompt query runs (migration 4) ----------------------------
    def insert_university_query_run(self, record: dict) -> None:
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO university_query_runs "
                "(run_id, prompt, intent, snapshot_id, focus_university_id, request_hash, result_sha256, "
                "osym_verified, coefficients_calibrated, query_spec_json, request_json, result_json, "
                "summary_json, detailed_statistics_json, manifest_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record["run_id"],
                    record["prompt"],
                    record["intent"],
                    record.get("snapshot_id"),
                    record.get("focus_university_id"),
                    record["request_hash"],
                    record["result_sha256"],
                    1 if record.get("osym_verified") else 0,
                    1 if record.get("coefficients_calibrated") else 0,
                    json.dumps(record["query_spec"], ensure_ascii=False),
                    json.dumps(record["request"], ensure_ascii=False),
                    json.dumps(record["result"], ensure_ascii=False),
                    json.dumps(record["summary"], ensure_ascii=False),
                    json.dumps(record["detailed_statistics"], ensure_ascii=False),
                    json.dumps(record["manifest"], ensure_ascii=False),
                    record["created_at"],
                ),
            )

    def _university_query_row(self, row, *, include_payload: bool) -> dict:
        qspec = json.loads(row["query_spec_json"])
        summary = json.loads(row["summary_json"])
        out: dict = {
            "run_id": row["run_id"],
            "prompt": row["prompt"],
            "intent": row["intent"],
            "snapshot_id": row["snapshot_id"],
            "focus_university_id": row["focus_university_id"],
            "focus_university_name": qspec.get("focus_university_name"),
            "request_hash": row["request_hash"],
            "result_sha256": row["result_sha256"],
            "osym_verified": bool(row["osym_verified"]),
            "coefficients_calibrated": bool(row["coefficients_calibrated"]),
            "headline": summary.get("headline"),
            "direct_answer": summary.get("direct_answer"),
            "created_at": row["created_at"],
        }
        if include_payload:
            out["query_spec"] = qspec
            out["request"] = json.loads(row["request_json"])
            out["result"] = json.loads(row["result_json"])
            out["summary"] = summary
            out["detailed_statistics"] = json.loads(row["detailed_statistics_json"])
            out["manifest"] = json.loads(row["manifest_json"])
        return out

    def university_query_runs(self, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM university_query_runs ORDER BY created_at DESC, run_id DESC LIMIT ?",
            (limit,),
        )
        return [self._university_query_row(r, include_payload=False) for r in rows]

    def university_query_run(self, run_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM university_query_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        return self._university_query_row(row, include_payload=True) if row else None

    # candidate population v2 runs (migration 5) ----------------------------
    def insert_candidate_v2_run(self, record: dict) -> None:
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO candidate_v2_runs "
                "(run_id, cohort_id, size, seed, request_hash, request_json, manifest_json, "
                "summary_json, diagnostics_json, candidates_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record["run_id"],
                    record["cohort_id"],
                    int(record["size"]),
                    int(record["seed"]),
                    record["request_hash"],
                    json.dumps(record["request"], ensure_ascii=False),
                    json.dumps(record["manifest"], ensure_ascii=False),
                    json.dumps(record["summary"], ensure_ascii=False),
                    json.dumps(record["diagnostics"], ensure_ascii=False),
                    json.dumps(record["candidates"], ensure_ascii=False),
                    record["created_at"],
                ),
            )

    def _candidate_v2_row(self, row, *, include_payload: bool, include_candidates: bool = False) -> dict:
        summary = json.loads(row["summary_json"])
        manifest = json.loads(row["manifest_json"])
        req = json.loads(row["request_json"])
        out: dict = {
            "run_id": row["run_id"],
            "cohort_id": row["cohort_id"],
            "size": int(row["size"]),
            "seed": int(row["seed"]),
            "scenario_preset": req.get("scenario_preset"),
            "academic_preset": req.get("academic_preset"),
            "economic_preset": req.get("economic_preset"),
            "intelligence_preset": req.get("intelligence_preset"),
            "method_a_preset": req.get("method_a_preset"),
            "run_method_b": bool(req.get("run_method_b")),
            "method_b_mode": req.get("method_b_mode"),
            "generated_count": summary.get("method_a", {}).get("generated"),
            "mean_list_length": summary.get("method_a", {}).get("mean_length"),
            "created_at": row["created_at"],
        }
        if include_payload:
            out["request"] = req
            out["manifest"] = manifest
            out["summary"] = summary
            out["diagnostics"] = json.loads(row["diagnostics_json"])
        if include_candidates:
            out["candidates"] = json.loads(row["candidates_json"])
        return out

    def candidate_v2_runs(self, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM candidate_v2_runs ORDER BY created_at DESC, run_id DESC LIMIT ?",
            (limit,),
        )
        return [self._candidate_v2_row(r, include_payload=False) for r in rows]

    def candidate_v2_run(self, run_id: str, *, include_candidates: bool = False) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM candidate_v2_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        return self._candidate_v2_row(row, include_payload=True, include_candidates=include_candidates) if row else None
