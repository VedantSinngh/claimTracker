/**
 * src/lib/monitoring.ts
 * ──────────────────────
 * Pure helpers for the Model health page, kept out of the component so they
 * are unit-tested directly.
 */
import type { DriftLevel, ModelHealthResponse } from "@/lib/api/types";

/** 0.1234 → "12.3%"; null → "—". */
export function formatRate(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

/** 1234.5 → "1.23 s", 87 → "87 ms". */
export function formatMs(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return value >= 1000 ? `${(value / 1000).toFixed(2)} s` : `${Math.round(value)} ms`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-11-30" → "Nov 30". Parsed by hand so the label never shifts a day with the viewer's time zone. */
export function formatWeek(isoDate: string): string {
  const [, month, day] = isoDate.split("-").map(Number);
  if (!month || !day) return isoDate;
  return `${MONTHS[month - 1]} ${day}`;
}

export interface DriftBadge {
  label: string;
  /** Icon + label carry the state; colour is never the only signal. */
  icon: string;
  classes: string;
}

const DRIFT_BADGES: Record<DriftLevel, DriftBadge> = {
  stable: { label: "Stable", icon: "✓", classes: "border-green-300 bg-green-50 text-green-900" },
  moderate: { label: "Moderate shift", icon: "⚠", classes: "border-amber-300 bg-amber-50 text-amber-900" },
  significant: { label: "Significant shift", icon: "✕", classes: "border-red-300 bg-red-50 text-red-900" },
  insufficient_data: {
    label: "Not enough data",
    icon: "…",
    classes: "border-slate-300 bg-slate-50 text-slate-700",
  },
};

export function driftBadge(level: DriftLevel): DriftBadge {
  return DRIFT_BADGES[level] ?? DRIFT_BADGES.insufficient_data;
}

export function humaniseMetric(metric: string): string {
  const text = metric.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export interface ShareBin {
  bin: string;
  /** Share of the window's decisions in this bin, 0–100. */
  current: number;
  baseline: number;
  currentCount: number;
  baselineCount: number;
}

/**
 * The two windows hold different numbers of decisions, so raw counts would
 * compare volume rather than shape. Charts plot each window's share instead.
 */
export function toShareHistogram(
  histogram: ModelHealthResponse["confidence"]["histogram"],
): ShareBin[] {
  const totalCurrent = histogram.reduce((sum, b) => sum + b.current, 0);
  const totalBaseline = histogram.reduce((sum, b) => sum + b.baseline, 0);
  const pct = (n: number, total: number) => (total ? Math.round((n / total) * 1000) / 10 : 0);
  return histogram.map((b) => ({
    bin: b.bin,
    current: pct(b.current, totalCurrent),
    baseline: pct(b.baseline, totalBaseline),
    currentCount: b.current,
    baselineCount: b.baseline,
  }));
}

const STAGE_LABELS: Record<string, string> = {
  total: "Total pipeline",
  ocr: "OCR",
  llm_extraction: "LLM extraction",
  rag_retrieval: "RAG retrieval",
  rag_policy_check: "LLM policy decision",
  completeness: "Completeness check",
  amount_check: "Amount check",
  consistency_check: "Consistency check",
  exclusion_check: "Exclusion check",
};

export function stageLabel(stage: string): string {
  return STAGE_LABELS[stage] ?? humaniseMetric(stage);
}
