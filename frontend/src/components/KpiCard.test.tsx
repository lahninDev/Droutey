import { cleanup, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../test-utils";
import { KpiCard } from "./KpiCard";
import { deltaPercent } from "./ui-helpers";

beforeEach(() => stubMatchMedia());
afterEach(() => cleanup());

describe("KpiCard", () => {
  it("shows value and a delta against the previous period", () => {
    renderWithTheme(
      <KpiCard label="Requests" value="120" delta={{ current: 120, previous: 100, goodWhen: "up" }} />,
    );
    expect(screen.getByText("Requests")).toBeInTheDocument();
    expect(screen.getByText("120")).toBeInTheDocument();
    expect(screen.getByText("20%")).toBeInTheDocument();
    expect(screen.getByText(/increase compared with the previous period/)).toBeInTheDocument();
  });

  it("hides the delta when the previous value is 0 or null", () => {
    renderWithTheme(
      <>
        <KpiCard label="A" value="5" delta={{ current: 5, previous: 0, goodWhen: "up" }} />
        <KpiCard label="B" value="5" delta={{ current: 5, previous: null, goodWhen: "up" }} />
      </>,
    );
    expect(screen.queryByText(/compared with the previous period/)).not.toBeInTheDocument();
  });

  it("computes percentages", () => {
    expect(deltaPercent({ current: 90, previous: 100, goodWhen: "down" })).toBeCloseTo(-10);
    expect(deltaPercent({ current: 1, previous: 0, goodWhen: "up" })).toBeNull();
  });

  it("renders a sparkline and keeps its space while loading", () => {
    const { rerender } = renderWithTheme(
      <KpiCard label="Spend" value="$1" sparkline={[1, 2, 3]} sparklineLabel="Spend per hour" />,
    );
    expect(screen.getByRole("img", { name: /Spend per hour/ })).toBeInTheDocument();
    rerender(<KpiCard label="Spend" value="$1" sparkline={[1, 2, 3]} loading />);
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
    expect(screen.queryByText("$1")).not.toBeInTheDocument();
  });
});
