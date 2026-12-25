import { cleanup, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../test-utils";
import { KeysPage } from "./KeysPage";

const KEY_ID = "11111111-1111-4111-8111-111111111111";

const fetchControl = vi.hoisted(() => {
  const NativeRequest = globalThis.Request;
  function RelativeRequest(input: RequestInfo | URL, init?: RequestInit): Request {
    const absolute = typeof input === "string" && input.startsWith("/") ? `http://localhost${input}` : input;
    return new NativeRequest(absolute, init);
  }
  const json = (body: unknown) =>
    new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  vi.stubGlobal("Request", RelativeRequest);
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof NativeRequest ? input : new NativeRequest(input, init);
    const path = new URL(request.url).pathname;
    if (path === "/api/v1/keys") {
      return json([
        {
          id: "11111111-1111-4111-8111-111111111111",
          name: "hermes-agent",
          key_prefix: "drt_abcd",
          provider_id: "22222222-2222-4222-8222-222222222222",
          provider_name: "main",
          status: "active",
          allowed_models: ["gpt-4o", "gpt-4o-mini", "o3-*", "o4-*"],
          rpm_limit: 60,
          max_concurrency: null,
          daily_request_limit: null,
          daily_cost_limit: "5",
          monthly_cost_limit: null,
          max_request_seconds: null,
          expires_at: null,
          last_used_at: new Date(Date.now() - 5 * 60_000).toISOString(),
          revoked_at: null,
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-01T00:00:00Z",
        },
      ]);
    }
    if (path === "/api/v1/active-requests") {
      return json([
        { request_id: "33333333-3333-4333-8333-333333333333", key_id: "11111111-1111-4111-8111-111111111111", key_name: "hermes-agent", provider_id: "22222222-2222-4222-8222-222222222222", model: "gpt-4o", stream: true, age_ms: 10, started_at: "2026-12-20T00:00:00Z" },
        { request_id: "44444444-4444-4444-8444-444444444444", key_id: "11111111-1111-4111-8111-111111111111", key_name: "hermes-agent", provider_id: "22222222-2222-4222-8222-222222222222", model: "gpt-4o", stream: false, age_ms: 20, started_at: "2026-12-20T00:00:00Z" },
      ]);
    }
    return json(path === "/api/v1/meta" ? { version: "0.2.0", public_base_url: null } : []);
  });
  return {};
});

describe("KeysPage", () => {
  beforeEach(() => {
    stubMatchMedia();
    void fetchControl;
  });
  afterEach(cleanup);

  it("shows model chips collapsed, relative last-used time and the live count", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    renderWithTheme(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <KeysPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByRole("link", { name: "hermes-agent" })).toHaveAttribute("href", `/keys/${KEY_ID}`);
    expect(screen.getByText("gpt-4o-mini")).toBeInTheDocument();
    expect(screen.getByText("+2")).toBeInTheDocument();
    expect(screen.queryByText("o3-*")).not.toBeInTheDocument();
    expect(screen.getByText("5 min ago")).toBeInTheDocument();
    expect(screen.getByText(/60 rpm/)).toBeInTheDocument();
    expect(await screen.findByLabelText("2 in-flight")).toBeInTheDocument();
  });
});
