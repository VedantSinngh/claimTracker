import { render, screen } from "@testing-library/react";

import type { DecisionResponse } from "@/lib/api/types";

import { AnomalyNotice, percentileLabel } from "./AnomalyNotice";

function decision(overrides: Partial<DecisionResponse>): DecisionResponse {
  return {
    id: "d1",
    outcome: "NEEDS_REVIEW",
    reason: null,
    cited_clauses: null,
    executive_summary: null,
    confidence_score: null,
    model_name: null,
    prompt_version: null,
    decided_at: "2026-12-01T00:00:00Z",
    anomaly_score: null,
    anomaly_details: null,
    ...overrides,
  };
}

describe("AnomalyNotice", () => {
  it("renders nothing without a score (claimants never get one)", () => {
    const { container } = render(<AnomalyNotice decision={decision({})} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows a quiet line for a typical claim", () => {
    render(
      <AnomalyNotice
        decision={decision({
          anomaly_score: 0.42,
          anomaly_details: { model_version: "anomaly_v1", flagged: false, threshold: 0.95, reasons: [], features: {} },
        })}
      />,
    );
    expect(screen.getByText(/looks typical/)).toHaveTextContent("42nd percentile");
  });

  it("lists the reasons and says it is advisory when flagged", () => {
    render(
      <AnomalyNotice
        decision={decision({
          anomaly_score: 0.991,
          anomaly_details: {
            model_version: "anomaly_v1",
            flagged: true,
            threshold: 0.95,
            reasons: [
              { feature: "claim_to_bill_ratio", z: 9.1, message: "Claimed amount is well above the bill total" },
            ],
            features: {},
          },
        })}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Unusual billing pattern: 99th percentile");
    expect(screen.getByText("Claimed amount is well above the bill total")).toBeInTheDocument();
    expect(screen.getByText(/did not change the decision/)).toBeInTheDocument();
  });
});

describe("percentileLabel", () => {
  it.each([
    [0.01, "1st"],
    [0.02, "2nd"],
    [0.03, "3rd"],
    [0.11, "11th"],
    [0.12, "12th"],
    [0.13, "13th"],
    [0.21, "21st"],
    [0.95, "95th"],
    [0.9971, "99th"],
    [1, "99th"],
  ])("%s → %s", (score, expected) => {
    expect(percentileLabel(score)).toBe(`${expected} percentile`);
  });
});
