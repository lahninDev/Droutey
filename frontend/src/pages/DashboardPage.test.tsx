import { cleanup, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../test-utils";
import { DashboardPage } from "./DashboardPage";

// The Traffic Flow map has its own tests.
vi.mock("../components/flow/TrafficFlow", () => ({ TrafficFlow: () => null }));

const mocks = vi.hoisted(() => ({
  timeseries: vi.fn(),
  summary: vi.fn(),
  active: vi.fn(),
  requests: vi.fn(),
  keys: vi.fn(),
}));

vi.mock("../api/queries", () => ({
  useUsageTimeseriesQuery: mocks.timeseries,
  useUsageSummaryQuery: mocks.summary,
  useActiveRequestsQuery: mocks.active,
  useRequestsQuery: mocks.requests,
  useKeysQuery: mocks.keys,
}));

const ZERO = {
  requests: 0, success: 0, rejected: 0, failed: 0, input_tokens: 0, output_tokens: 0,
  cache_read_tokens: 0, cache_write_tokens: 0, estimated_cost: "0",
};

function point(overrides: Partial<typeof ZERO>) {
  return { start: "2026-12-20T10:00:00.000Z", ...ZERO, ...overrides };
}

function timeseries(points: ReturnType<typeof point>[], previous: Partial<typeof ZERO>, previousComplete = true) {
  return {
    data: {
      range: "24h", bucket: "hour", start: "x", end: "y", points,
      previous: { ...ZERO, ...previous }, previous_complete: previousComplete,
    },
    isPending: false, isError: false, error: null,
  };
}

function keyUsage(name: string, daily: string | null, monthly: string | null) {
  return {
    key_id: name, key_name: name, provider_id: "p", status: "active", requests: 1, input_tokens: 1, output_tokens: 1,
    cache_read_tokens: 0, cache_write_tokens: 0, estimated_cost: "1.00", daily_cost_limit: daily, monthly_cost_limit: monthly,
  };
}

function summary(byKey: ReturnType<typeof keyUsage>[]) {
  return {
    data: { period: "day", period_start: "2026-12-20", totals: ZERO, outcomes: {}, by_key: byKey, by_provider: [] },
    isPending: false, isError: false, error: null,
  };
}

const IDLE = { data: [], isPending: false, isError: false, error: null };
const NO_REQUESTS = { data: { pages: [{ items: [], next_cursor: null }] }, isPending: false, isError: false, error: null };

function setup(options: {
  series?: ReturnType<typeof timeseries>;
  day?: ReturnType<typeof summary>;
  active?: unknown;
  recent?: unknown;
  keys?: unknown;
}) {
  mocks.timeseries.mockReturnValue(options.series ?? timeseries([point({})], {}));
  mocks.summary.mockReturnValue(options.day ?? summary([]));
  mocks.active.mockReturnValue(options.active ?? IDLE);
  mocks.requests.mockReturnValue(options.recent ?? NO_REQUESTS);
  mocks.keys.mockReturnValue(options.keys ?? IDLE);
  return renderWithTheme(
    <MemoryRouter>
      <DashboardPage />
    </MemoryRouter>,
  );
}

function kpi(label: string): HTMLElement {
  const card = screen.getByText(label).closest(".mantine-Card-root");
  if (!(card instanceof HTMLElement)) {
    throw new Error(`No KPI card for ${label}`);
  }
  return card;
}

beforeEach(() => {
  stubMatchMedia();
  vi.clearAllMocks();
});
afterEach(cleanup);

describe("DashboardPage", () => {
  it("computes success rate as success / (requests - rejected)", () => {
    setup({ series: timeseries([point({ requests: 12, success: 9, rejected: 2, failed: 1 })], {}) });
    const card = kpi("Success rate");
    expect(within(card).getByText("90%")).toBeTruthy();
    expect(within(card).getByText("2 rejected")).toBeTruthy();
  });

  it("shows a dash when every request was rejected (division by zero)", () => {
    setup({ series: timeseries([point({ requests: 3, rejected: 3 })], {}) });
    expect(within(kpi("Success rate")).getByText("—")).toBeTruthy();
  });

  it("hides deltas when the previous window is incomplete and shows them otherwise", () => {
    const points = [point({ requests: 20, success: 20 })];
    setup({ series: timeseries(points, { requests: 10, success: 10 }, false) });
    expect(within(kpi("Requests")).queryByText("vs prev.")).toBeNull();
    cleanup();
    setup({ series: timeseries(points, { requests: 10, success: 10 }, true) });
    expect(within(kpi("Requests")).getByText("vs prev.")).toBeTruthy();
    expect(within(kpi("Requests")).getByText("100%")).toBeTruthy();
  });

  it("sums spend exactly and marks it as an estimate", () => {
    setup({ series: timeseries([point({ estimated_cost: "0.100000" }), point({ estimated_cost: "0.200000" })], {}) });
    expect(within(kpi("Est. spend")).getByText("$0.30 (est.)")).toBeTruthy();
  });

  it("lists only keys with a configured limit and states what limits do", () => {
    setup({ day: summary([keyUsage("limited", "5.00", null), keyUsage("unlimited", null, null)]) });
    expect(screen.getByText("limited")).toBeTruthy();
    expect(screen.queryByText("unlimited")).toBeNull();
    expect(screen.getByText(/Limits block new requests until the period resets \(UTC\)/)).toBeTruthy();
    expect(screen.queryByText(/disable the key/i)).toBeNull();
  });

  it("shows an empty state when no limits are configured", () => {
    setup({ day: summary([keyUsage("unlimited", null, null)]) });
    expect(screen.getByText("No limits configured")).toBeTruthy();
    // CTAs point to where limits are actually set.
    expect(screen.getByRole("link", { name: "Set a key limit" })).toHaveAttribute("href", "/keys");
    expect(screen.getByRole("link", { name: "Set a provider limit" })).toHaveAttribute("href", "/providers");
    expect(screen.getByRole("button", { name: "Add limit" })).toBeInTheDocument();
  });

  it("shows empty states for no active and no recent requests", () => {
    setup({});
    expect(screen.getByText("No requests in flight")).toBeTruthy();
    expect(screen.getByText("No requests yet.")).toBeTruthy();
  });
});

describe("DashboardPage daily request limits", () => {
  it("shows a daily request bar from the key's own limit", () => {
    setup({
      day: summary([keyUsage("opencode", null, null)]),
      keys: { data: [{ id: "opencode", daily_request_limit: 300 }], isPending: false, isError: false, error: null },
    });
    expect(screen.getByRole("link", { name: "opencode" })).toHaveAttribute("href", "/keys/opencode");
    expect(screen.getByRole("progressbar", { name: /Daily requests: 0% of limit used/ })).toBeInTheDocument();
  });
});
