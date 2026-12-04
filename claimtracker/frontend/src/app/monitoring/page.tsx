"use client";

/**
 * src/app/monitoring/page.tsx
 * ────────────────────────────
 * Model health: is the AI still behaving the way it did when we trusted it?
 *
 * Backed by GET /analytics/model-health. Reads top to bottom in the order an
 * on-call reviewer would ask the questions: any alerts → did the inputs or
 * outputs drift (PSI) → do humans still agree with the model → where does
 * the time go.
 *
 * Chart conventions: the current window is the one blue series; the baseline
 * is a muted grey reference, not a second category. Distributions are
 * plotted as each window's *share* so differing volumes don't masquerade as
 * a shape change. Every chart has a tooltip and the numbers are also in a
 * table, so nothing is reachable only by hover or colour.
 */
import { useCallback, useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Alert } from "@/components/Alert";
import { EmptyState } from "@/components/EmptyState";
import { RouteGuard } from "@/components/RouteGuard";
import { Spinner } from "@/components/Spinner";
import { ApiError, analyticsApi } from "@/lib/api/client";
import type { ModelHealthResponse } from "@/lib/api/types";
import {
  driftBadge,
  formatMs,
  formatRate,
  formatWeek,
  humaniseMetric,
  stageLabel,
  toShareHistogram,
} from "@/lib/monitoring";

const CURRENT = "#2a78d6"; // categorical slot 1 (reference palette)
const BASELINE = "#a8a7a0"; // muted reference
const GRID = "#e5e7eb";
const AXIS = { fontSize: 12, fill: "#52514e" };

const WINDOWS = [7, 14, 30] as const;

function StatTile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="card p-4">
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums text-slate-900">{value}</p>
      {hint && <p className="mt-1 text-xs text-slate-500">{hint}</p>}
    </div>
  );
}

function Section({ title, description, children }: {
  title: string;
  description?: string;
  children: React.ReactNode;
}) {
  return (
    <section className="card">
      <div className="card-header">
        <h2 className="card-title">{title}</h2>
        {description && <p className="mt-1 text-sm text-slate-500">{description}</p>}
      </div>
      <div className="p-4">{children}</div>
    </section>
  );
}

function ModelHealthView() {
  const [windowDays, setWindowDays] = useState<number>(7);
  const [data, setData] = useState<ModelHealthResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        setData(await analyticsApi.modelHealth(windowDays, signal));
      } catch (cause) {
        if (signal?.aborted) return;
        setError(cause instanceof ApiError ? cause.detail : "Could not load model health.");
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [windowDays],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Model health</h1>
          <p className="mt-1 text-sm text-slate-500">
            Drift, reviewer agreement and latency of the claim-decision pipeline.
          </p>
        </div>
        <div className="flex items-center gap-2" role="group" aria-label="Current window">
          {WINDOWS.map((days) => (
            <button
              key={days}
              type="button"
              onClick={() => setWindowDays(days)}
              aria-pressed={windowDays === days}
              className={windowDays === days ? "btn-primary" : "btn-secondary"}
            >
              Last {days} days
            </button>
          ))}
        </div>
      </div>

      {loading && !data && <Spinner label="Computing model health" />}
      {error && <Alert variant="error">{error}</Alert>}

      {data && data.volume.current + data.volume.baseline === 0 && (
        <EmptyState
          title="No decisions yet"
          description="Once claims have been processed, drift and agreement metrics appear here."
        />
      )}

      {data && data.volume.current + data.volume.baseline > 0 && (
        <HealthReport data={data} />
      )}
    </div>
  );
}

function HealthReport({ data }: { data: ModelHealthResponse }) {
  const shares = toShareHistogram(data.confidence.histogram);
  const agreement = data.human_agreement;
  const automation = data.automation;
  const thresholdBin = `${(Math.floor(data.confidence.threshold * 10) / 10).toFixed(1)}–${(
    Math.floor(data.confidence.threshold * 10) / 10 + 0.1
  ).toFixed(1)}`;

  return (
    <>
      {/* ── Alerts ─────────────────────────────────────────────── */}
      {data.alerts.length > 0 ? (
        <div className="space-y-2">
          {data.alerts.map((alert) => (
            <Alert
              key={alert.message}
              variant={alert.severity === "high" ? "error" : "warning"}
              title={alert.severity === "high" ? "Needs attention" : "Watch"}
            >
              {alert.message}
            </Alert>
          ))}
        </div>
      ) : (
        <Alert variant="success" title="No alerts">
          No drift or agreement thresholds crossed in the last {data.window_days} days.
        </Alert>
      )}

      {/* ── Headline numbers ───────────────────────────────────── */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatTile
          label="Decisions"
          value={String(data.volume.current)}
          hint={`${data.volume.baseline} in the ${data.baseline_days}-day baseline`}
        />
        <StatTile
          label="Decided automatically"
          value={formatRate(automation.auto_decision_rate)}
          hint={`${formatRate(automation.needs_review_rate)} sent to a reviewer`}
        />
        <StatTile
          label="Reviewer agreement"
          value={formatRate(agreement.agreement_rate)}
          hint={`${agreement.overrides} of ${agreement.reviewed_auto_decisions} reviewed auto-decisions reversed · baseline ${formatRate(agreement.baseline_override_rate)} reversed`}
        />
        <StatTile
          label="Pipeline errors"
          value={formatRate(automation.pipeline_error_rate)}
          hint={`${automation.pipeline_errors} runs fell back to manual review`}
        />
      </div>

      {/* ── Drift ──────────────────────────────────────────────── */}
      <Section
        title="Drift vs baseline"
        description={`Population Stability Index, last ${data.window_days} days against the ${data.baseline_days} days before. Below 0.10 is stable, 0.10–0.25 a moderate shift, above 0.25 significant.`}
      >
        <ul className="grid gap-3 sm:grid-cols-2">
          {data.drift.map((d) => {
            const badge = driftBadge(d.level);
            return (
              <li key={d.metric} className="flex items-center justify-between rounded-md border border-slate-200 p-3">
                <div>
                  <p className="font-medium text-slate-900">{humaniseMetric(d.metric)}</p>
                  <p className="text-sm tabular-nums text-slate-500">
                    PSI {d.psi === null ? "—" : d.psi.toFixed(3)}
                  </p>
                </div>
                <span className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium ${badge.classes}`}>
                  <span aria-hidden="true">{badge.icon}</span>
                  {badge.label}
                </span>
              </li>
            );
          })}
        </ul>
      </Section>

      {/* ── Confidence distribution ────────────────────────────── */}
      <Section
        title="LLM confidence distribution"
        description={`Share of each window's decisions per confidence band. Mean ${formatRate(
          data.confidence.current.mean,
        )} now vs ${formatRate(data.confidence.baseline.mean)} in the baseline; claims below ${formatRate(
          data.confidence.threshold,
          0,
        )} go to a reviewer.`}
      >
        <div className="h-72" role="img" aria-label="Confidence distribution, current window versus baseline">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={shares} barGap={2} margin={{ top: 24, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke={GRID} />
              <XAxis dataKey="bin" tick={AXIS} tickLine={false} axisLine={{ stroke: GRID }} />
              <YAxis tick={AXIS} tickLine={false} axisLine={false} unit="%" width={44} />
              <Tooltip
                formatter={(value: number, name: string, item) => {
                  const count = name === "Current" ? item.payload.currentCount : item.payload.baselineCount;
                  return [`${value}% (${count})`, name];
                }}
                cursor={{ fill: "rgba(15, 23, 42, 0.04)" }}
              />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <ReferenceLine
                x={thresholdBin}
                stroke="#52514e"
                strokeDasharray="4 4"
                label={{ value: "review threshold", position: "top", fontSize: 11, fill: "#52514e" }}
              />
              <Bar dataKey="baseline" name="Baseline" fill={BASELINE} radius={[4, 4, 0, 0]} />
              <Bar dataKey="current" name="Current" fill={CURRENT} radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer text-slate-600">Show as table</summary>
          <table className="mt-2 w-full text-left tabular-nums">
            <thead className="text-slate-500">
              <tr><th className="py-1">Confidence</th><th>Current</th><th>Baseline</th></tr>
            </thead>
            <tbody>
              {shares.map((b) => (
                <tr key={b.bin} className="border-t border-slate-100">
                  <td className="py-1">{b.bin}</td>
                  <td>{b.current}% ({b.currentCount})</td>
                  <td>{b.baseline}% ({b.baselineCount})</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      </Section>

      {/* ── Weekly trend: two single-series charts, never a dual axis ── */}
      {data.weekly.length > 1 && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Section title="Mean confidence per week">
            <div className="h-56">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={data.weekly} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
                  <CartesianGrid vertical={false} stroke={GRID} />
                  <XAxis dataKey="week_start" tickFormatter={formatWeek} tick={AXIS} tickLine={false} axisLine={{ stroke: GRID }} />
                  <YAxis domain={[0, 1]} tick={AXIS} tickLine={false} axisLine={false} width={36} />
                  <Tooltip labelFormatter={(w: string) => `Week of ${formatWeek(w)}`}
                           formatter={(v: number) => [formatRate(v), "Mean confidence"]} />
                  <ReferenceLine y={data.confidence.threshold} stroke="#52514e" strokeDasharray="4 4" />
                  <Line type="monotone" dataKey="mean_confidence" stroke={CURRENT} strokeWidth={2}
                        dot={{ r: 4 }} activeDot={{ r: 6 }} connectNulls name="Mean confidence" />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </Section>
          <Section title="Share sent to review per week">
            <div className="h-56">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={data.weekly} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
                  <CartesianGrid vertical={false} stroke={GRID} />
                  <XAxis dataKey="week_start" tickFormatter={formatWeek} tick={AXIS} tickLine={false} axisLine={{ stroke: GRID }} />
                  <YAxis domain={[0, 1]} tickFormatter={(v: number) => formatRate(v, 0)}
                         tick={AXIS} tickLine={false} axisLine={false} width={44} />
                  <Tooltip labelFormatter={(w: string) => `Week of ${formatWeek(w)}`}
                           formatter={(v: number) => [formatRate(v), "Needs review"]} />
                  <Line type="monotone" dataKey="needs_review_rate" stroke={CURRENT} strokeWidth={2}
                        dot={{ r: 4 }} activeDot={{ r: 6 }} name="Needs review" />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </Section>
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        {/* ── Latency ─────────────────────────────────────────── */}
        <Section title="Latency per stage" description={`p50 / p95 over the last ${data.window_days} days.`}>
          {data.latency.length === 0 ? (
            <p className="text-sm text-slate-500">No timed pipeline runs in this window.</p>
          ) : (
            <table className="w-full text-left text-sm tabular-nums">
              <thead className="text-slate-500">
                <tr><th className="py-1">Stage</th><th>p50</th><th>p95</th><th>Runs</th></tr>
              </thead>
              <tbody>
                {data.latency.map((row) => (
                  <tr key={row.stage} className={`border-t border-slate-100 ${row.stage === "total" ? "font-medium" : ""}`}>
                    <td className="py-1">{stageLabel(row.stage)}</td>
                    <td>{formatMs(row.p50_ms)}</td>
                    <td>{formatMs(row.p95_ms)}</td>
                    <td>{row.n}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Section>

        {/* ── Who decided ─────────────────────────────────────── */}
        <Section title="Which step decided" description="The validator that ended the chain, current window.">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="text-slate-500">
              <tr><th className="py-1">Step</th><th>Outcome</th><th>Claims</th><th>Share</th></tr>
            </thead>
            <tbody>
              {data.decided_by.map((row) => (
                <tr key={`${row.validator}-${row.outcome}`} className="border-t border-slate-100">
                  <td className="py-1">{stageLabel(row.validator)}</td>
                  <td>{row.outcome.replace("_", " ").toLowerCase()}</td>
                  <td>{row.count}</td>
                  <td>{formatRate(row.share)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      </div>

      {/* ── Prompt / model versions ────────────────────────────── */}
      <Section
        title="By prompt and model version"
        description="Compare a new prompt version against the one it replaced before rolling it out fully."
      >
        <table className="w-full text-left text-sm tabular-nums">
          <thead className="text-slate-500">
            <tr>
              <th className="py-1">Prompt</th><th>Model</th><th>Decisions</th>
              <th>Mean confidence</th><th>Override rate</th>
            </tr>
          </thead>
          <tbody>
            {data.by_prompt_version.map((row) => (
              <tr key={`${row.prompt_version}-${row.model_name}`} className="border-t border-slate-100">
                <td className="py-1">{row.prompt_version}</td>
                <td>{row.model_name}</td>
                <td>{row.decisions}</td>
                <td>{formatRate(row.mean_confidence)}</td>
                <td>{formatRate(row.override_rate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Section>

      <p className="text-xs text-slate-400">
        Generated {new Date(data.generated_at).toLocaleString()}.
      </p>
    </>
  );
}

export default function ModelHealthPage() {
  return (
    <RouteGuard roles={["reviewer", "admin"]}>
      <ModelHealthView />
    </RouteGuard>
  );
}
