import { cleanup, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../test-utils";
import { Sparkline } from "./Sparkline";
import { describeSeries } from "./ui-helpers";

beforeEach(() => stubMatchMedia());
afterEach(() => cleanup());

describe("Sparkline", () => {
  it("is an image with a text summary", () => {
    renderWithTheme(<Sparkline data={[1, 5, 3]} ariaLabel="Requests per hour" />);
    const chart = screen.getByRole("img");
    expect(chart).toHaveAccessibleName("Requests per hour: 3 values, latest 3, peak 5");
    expect(chart.querySelectorAll("path")).toHaveLength(2);
  });

  it("handles empty data with a placeholder line", () => {
    renderWithTheme(<Sparkline data={[]} ariaLabel="Spend" />);
    const chart = screen.getByRole("img");
    expect(chart).toHaveAccessibleName("Spend: no data");
    expect(chart.querySelector("line")).not.toBeNull();
    expect(chart.querySelector("path")).toBeNull();
  });

  it("draws flat and single-value series without NaN", () => {
    const { container } = renderWithTheme(
      <>
        <Sparkline data={[4, 4, 4]} ariaLabel="Flat" />
        <Sparkline data={[7]} ariaLabel="Single" />
      </>,
    );
    const paths = Array.from(container.querySelectorAll("path")).map((p) => p.getAttribute("d") ?? "");
    expect(paths).toHaveLength(4);
    for (const d of paths) {
      expect(d).not.toContain("NaN");
      expect(d).not.toContain("Infinity");
    }
  });

  it("formats values in the summary", () => {
    expect(describeSeries([0.5, 1.25], (v) => `$${v.toFixed(2)}`)).toBe("2 values, latest $1.25, peak $1.25");
  });
});
