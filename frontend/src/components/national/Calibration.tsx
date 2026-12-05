import { Notice } from "@/components/Notices";
import { Badge } from "@/components/StatusBadge";
import type { PopulationCalibration } from "@/lib/api/v2";

/** Calibration mode of a population: never lets an uncalibrated build pass as the improved generator. */
export function CalibrationBadge({ calibration }: { calibration?: PopulationCalibration }) {
  if (!calibration) return <Badge tone="neutral" glyph="?">Calibration unknown</Badge>;
  if (calibration.mode === "national_age_seeds") return <Badge tone="good" glyph="✓" title={`Seed ${calibration.seed_sha256 ?? ""}`}>{calibration.label}</Badge>;
  if (calibration.mode === "ankara_marital_transfer") return <Badge tone="info">{calibration.label}</Badge>;
  return <Badge tone="warn" glyph="!" title={calibration.warning}>{calibration.label}</Badge>;
}

export function CalibrationWarning({ calibration }: { calibration?: PopulationCalibration }) {
  if (!calibration || calibration.calibrated) return null;
  return <Notice tone="warn" title="Not age-calibrated.">{calibration.warning}</Notice>;
}
