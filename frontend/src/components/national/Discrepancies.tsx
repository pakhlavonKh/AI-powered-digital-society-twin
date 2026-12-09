import { Badge } from "@/components/StatusBadge";
import type { DataQualityFlag } from "@/lib/api/v2";

/** Documented source discrepancies (data-quality flags), shown with summary, type and handling policy. */
export function Discrepancies({ flags }: { flags: DataQualityFlag[] }) {
  if (!flags.length) return null;
  return (
    <details>
      <summary>Documented source discrepancies ({flags.length})</summary>
      <ul className="small" style={{ margin: "6px 0 0", paddingLeft: 18 }}>
        {flags.map((d) => (
          <li key={d.flag_id}>
            <Badge tone={d.severity === "high" ? "warn" : "neutral"}>{d.severity}</Badge> <code>{d.flag_id}</code>: {d.summary}
            <span className="muted"> · {d.issue_type.replace(/_/g, " ")} · handling: {d.handling_policy.replace(/_/g, " ")}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}
