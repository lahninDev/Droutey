import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../test-utils";
import { KeysPage } from "./KeysPage";
import { ProvidersPage } from "./ProvidersPage";

const idle = { data: undefined, isPending: false, isError: false, error: null, mutate: vi.fn(), mutateAsync: vi.fn(), isPending_: false };
const ok = (data: unknown) => ({ ...idle, data });
const PROVIDERS = [
  { id: "p1", name: "openai-main", kind: "openai", base_url: "http://x/v1", credential_hint: "…0000", enabled: true,
    daily_cost_limit: null, monthly_cost_limit: null, key_count: 0 },
  { id: "p2", name: "anthropic-main", kind: "anthropic", base_url: "http://x", credential_hint: "…0000", enabled: true,
    daily_cost_limit: null, monthly_cost_limit: null, key_count: 0 },
];

vi.mock("../api/queries", () => ({
  useProvidersQuery: () => ok(PROVIDERS),
  useKeysQuery: () => ok([]),
  useActiveRequestsQuery: () => ok([]),
  useUsageSummaryQuery: () => ok({ by_key: [], by_provider: [] }),
  useMetaQuery: () => ok({ public_base_url: null }),
  useTemplatesQuery: () => ok({ providers: [], stale_notice: "Snapshot.", snapshot_date: "2026-12-20" }),
  useCreateKeyMutation: () => idle,
  useCreateProviderMutation: () => idle,
  useUpdateProviderMutation: () => idle,
  useRefreshTemplatesMutation: () => idle,
  useDeleteKeyMutation: () => idle,
  usePurgeRevokedKeysMutation: () => idle,
}));

function at(url: string, page: React.ReactNode) {
  return renderWithTheme(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[url]}>{page}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => stubMatchMedia());
afterEach(() => cleanup());

describe("deep links", () => {
  it("/providers?new=1 opens the create-provider modal", async () => {
    at("/providers?new=1", <ProvidersPage />);
    expect(await screen.findByRole("dialog", { name: "New provider" })).toBeInTheDocument();
  });

  it("/keys?new=1&provider_id=p2 opens the create-key modal with the provider preselected", async () => {
    at("/keys?new=1&provider_id=p2", <KeysPage />);
    const dialog = await screen.findByRole("dialog", { name: "Create key" });
    expect(dialog).toBeInTheDocument();
    expect(within(dialog).getByRole("textbox", { name: /Provider/ })).toHaveValue("anthropic-main (anthropic)");
  });

  it("without the parameter no modal opens", () => {
    at("/keys", <KeysPage />);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
