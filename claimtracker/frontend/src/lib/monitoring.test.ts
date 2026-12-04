import {
  driftBadge,
  formatMs,
  formatWeek,
  formatRate,
  humaniseMetric,
  stageLabel,
  toShareHistogram,
} from "./monitoring";

describe("formatRate", () => {
  it("formats a fraction as a percentage", () => {
    expect(formatRate(0.1234)).toBe("12.3%");
    expect(formatRate(1, 0)).toBe("100%");
  });

  it("shows a dash for missing values", () => {
    expect(formatRate(null)).toBe("—");
    expect(formatRate(undefined)).toBe("—");
    expect(formatRate(Number.NaN)).toBe("—");
  });
});

describe("formatWeek", () => {
  it("shortens ISO dates without time-zone drift", () => {
    expect(formatWeek("2026-11-30")).toBe("Nov 30");
    expect(formatWeek("2026-01-05")).toBe("Jan 5");
    expect(formatWeek("garbage")).toBe("garbage");
  });
});

describe("formatMs", () => {
  it("switches to seconds at one second", () => {
    expect(formatMs(87.4)).toBe("87 ms");
    expect(formatMs(1234.5)).toBe("1.23 s");
    expect(formatMs(null)).toBe("—");
  });
});

describe("driftBadge", () => {
  it("pairs every level with an icon and a label, not colour alone", () => {
    for (const level of ["stable", "moderate", "significant", "insufficient_data"] as const) {
      const badge = driftBadge(level);
      expect(badge.icon).not.toBe("");
      expect(badge.label).not.toBe("");
    }
    expect(driftBadge("significant").label).toBe("Significant shift");
  });
});

describe("toShareHistogram", () => {
  it("normalises each window to its own total", () => {
    const out = toShareHistogram([
      { bin: "0.0–0.5", current: 30, baseline: 10 },
      { bin: "0.5–1.0", current: 10, baseline: 90 },
    ]);
    expect(out[0]).toMatchObject({ current: 75, baseline: 10, currentCount: 30 });
    expect(out[1]).toMatchObject({ current: 25, baseline: 90, baselineCount: 90 });
  });

  it("returns zeros, not NaN, for an empty window", () => {
    const out = toShareHistogram([{ bin: "0.0–0.1", current: 0, baseline: 4 }]);
    expect(out[0].current).toBe(0);
    expect(out[0].baseline).toBe(100);
  });
});

describe("labels", () => {
  it("humanises metric and stage names", () => {
    expect(humaniseMetric("confidence_distribution")).toBe("Confidence distribution");
    expect(stageLabel("rag_policy_check")).toBe("LLM policy decision");
    expect(stageLabel("new_stage")).toBe("New stage");
  });
});
