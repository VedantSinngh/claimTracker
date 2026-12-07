/**
 * src/components/AnomalyNotice.tsx
 * ─────────────────────────────────
 * Reviewer-facing view of the IsolationForest anomaly score.
 *
 * The API only returns the score to reviewers and admins, so this renders
 * nothing for claimants. A flagged claim lists *why* (the features that were
 * far from typical); the copy says plainly that the score is advisory,
 * because it never changes a decision.
 */
import type { DecisionResponse } from "@/lib/api/types";

function ordinal(n: number): string {
  const rem100 = n % 100;
  if (rem100 >= 11 && rem100 <= 13) return `${n}th`;
  return `${n}${["th", "st", "nd", "rd"][n % 10] ?? "th"}`;
}

/** Rounds down and caps at the 99th: "100th percentile" does not exist and would over-claim. */
export function percentileLabel(score: number): string {
  return `${ordinal(Math.min(99, Math.max(0, Math.floor(score * 100))))} percentile`;
}

export function AnomalyNotice({ decision }: { decision: DecisionResponse | null }) {
  if (!decision || decision.anomaly_score === null || decision.anomaly_score === undefined) {
    return null;
  }
  const details = decision.anomaly_details;
  const score = decision.anomaly_score;

  if (!details?.flagged) {
    return (
      <p className="text-xs text-slate-500">
        Billing pattern looks typical ({percentileLabel(score)} on the anomaly model).
      </p>
    );
  }

  return (
    <div
      role="status"
      className="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900"
    >
      <p className="font-medium">
        <span aria-hidden="true">⚠ </span>
        Unusual billing pattern: {percentileLabel(score)}
      </p>
      {details.reasons.length > 0 && (
        <ul className="mt-1 list-disc pl-5">
          {details.reasons.map((reason) => (
            <li key={reason.feature}>{reason.message}</li>
          ))}
        </ul>
      )}
      <p className="mt-1 text-xs text-amber-800">
        Advisory only ({details.model_version}). It did not change the decision; check the bill
        before acting on it.
      </p>
    </div>
  );
}
