import { cleanup, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../test-utils";
import { LimitBar } from "./LimitBar";
import { limitLevel } from "./ui-helpers";

beforeEach(() => stubMatchMedia());
afterEach(() => cleanup());

describe("LimitBar", () => {
  it("uses ok / warning / exceeded thresholds", () => {
    expect(limitLevel(0)).toBe("ok");
    expect(limitLevel(0.79)).toBe("ok");
    expect(limitLevel(0.8)).toBe("warning");
    expect(limitLevel(0.99)).toBe("warning");
    expect(limitLevel(1)).toBe("exceeded");
    expect(limitLevel(1.5)).toBe("exceeded");
  });

  it("renders money usage with percentage and an accessible progress bar", () => {
    renderWithTheme(<LimitBar label="daily cost" used="0.41" limit="1.000000" />);
    expect(screen.getByText("$0.41 / $1.00 (41%)")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: "daily cost: 41% of limit used" });
    expect(bar.closest("[data-level]")?.getAttribute("data-level") ?? bar.getAttribute("data-level")).toBe("ok");
  });

  it("renders counts and caps the bar at 100%", () => {
    renderWithTheme(<LimitBar label="requests" used={1500} limit={1000} kind="count" />);
    expect(screen.getByText("1,500 / 1,000 (150%)")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
  });

  it("renders nothing without a limit", () => {
    const { container } = renderWithTheme(<LimitBar label="x" used="1" limit={null} />);
    expect(container.querySelector("[role=progressbar]")).toBeNull();
    expect(screen.queryByText("x")).not.toBeInTheDocument();
  });
});
