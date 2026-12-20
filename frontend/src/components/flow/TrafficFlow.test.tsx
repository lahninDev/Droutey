import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ModalsProvider } from "@mantine/modals";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../../test-utils";
import { TrafficFlow } from "./TrafficFlow";

const mocks = vi.hoisted(() => ({
  providers: vi.fn(), keys: vi.fn(), active: vi.fn(), summary: vi.fn(), settings: vi.fn(),
  updateKey: vi.fn(), updateProvider: vi.fn(), testProvider: vi.fn(),
  keyMutate: vi.fn(), providerMutate: vi.fn(), testMutate: vi.fn(),
}));
vi.mock("../../api/queries", () => ({
  useProvidersQuery: mocks.providers,
  useKeysQuery: mocks.keys,
  useActiveRequestsQuery: mocks.active,
  useUsageSummaryQuery: mocks.summary,
  useSettingsQuery: mocks.settings,
  useUpdateSettingsMutation: () => ({ mutate: vi.fn(), isPending: false }),
  useUpdateKeyMutation: () => ({ mutate: mocks.keyMutate, isPending: false }),
  useUpdateProviderMutation: () => ({ mutate: mocks.providerMutate, isPending: false }),
  useTestProviderMutation: () => ({ mutate: mocks.testMutate, isPending: false, isError: false, data: undefined }),
}));

const ok = (data: unknown) => ({ data, isPending: false, isError: false, error: null });
const PROVIDER = {
  id: "p1", name: "anthropic-main", kind: "anthropic", base_url: "http://x", credential_hint: "…0000", enabled: true,
  daily_cost_limit: null, monthly_cost_limit: null, key_count: 2,
};
const KEY = (id: string, status = "active") => ({
  id, name: id, provider_id: "p1", provider_name: "anthropic-main", key_prefix: `drt_${id}`, status,
  allowed_models: [], expires_at: null, last_used_at: null, revoked_at: null,
});

function render() {
  return renderWithTheme(
    <MemoryRouter>
      <ModalsProvider>
        <TrafficFlow />
      </ModalsProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  stubMatchMedia(false);
  window.localStorage.clear();
  mocks.providers.mockReturnValue(ok([PROVIDER]));
  mocks.keys.mockImplementation((filters: { include_revoked?: boolean }) =>
    ok(filters.include_revoked ? [KEY("hermes"), KEY("old-bot", "revoked")] : [KEY("hermes")]),
  );
  mocks.active.mockReturnValue(ok([{ request_id: "r1", key_id: "hermes", key_name: "hermes", provider_id: "p1", model: "m", stream: true, started_at: "", age_ms: 5 }]));
  mocks.summary.mockReturnValue(
    ok({
      by_provider: [{ provider_id: "p1", estimated_cost: "0.000200" }],
      by_key: [{ key_id: "hermes", requests: 7, estimated_cost: "0.000200" }],
    }),
  );
  mocks.settings.mockReturnValue(ok({ proxy_enabled: true }));
  mocks.keyMutate.mockClear();
  mocks.providerMutate.mockClear();
});
afterEach(() => cleanup());

describe("TrafficFlow", () => {
  it("renders provider and key nodes with descriptive names and a summary", () => {
    render();
    const region = screen.getByRole("region", { name: "Traffic flow" });
    expect(within(region).getByRole("button", { name: "Key hermes, active, 1 request in flight" })).toBeInTheDocument();
    expect(within(region).getByRole("button", { name: /Provider anthropic-main, enabled, 1 key, 1 request in flight/ })).toBeInTheDocument();
    expect(within(region).getByText("1 provider, 1 key, 1 request in flight")).toBeInTheDocument();
    // Cheap traffic is shown as <$0.01, never as free.
    expect(within(region).getByText("<$0.01 (est.)")).toBeInTheDocument();
  });

  it("hides revoked keys until 'Show revoked' is switched on", async () => {
    render();
    expect(screen.queryByText("old-bot")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("switch", { name: "Show revoked" }));
    expect(await screen.findByText("old-bot")).toBeInTheDocument();
    expect(mocks.keys).toHaveBeenLastCalledWith({ include_revoked: true });
  });

  it("collapses a provider to hide its keys", async () => {
    render();
    await userEvent.click(screen.getByRole("button", { name: "Hide keys" }));
    expect(screen.queryByText("hermes")).not.toBeInTheDocument();
    expect(JSON.parse(window.localStorage.getItem("droutey-flow-collapsed") ?? "[]")).toEqual(["p1"]);
  });

  it("offers a create-key deep link for providers without keys", () => {
    mocks.keys.mockReturnValue(ok([]));
    render();
    expect(screen.getByRole("link", { name: /Create key/ })).toHaveAttribute("href", "/keys?new=1&provider_id=p1");
  });

  it("shows an empty state with a provider deep link when there are no providers", () => {
    mocks.providers.mockReturnValue(ok([]));
    render();
    expect(screen.getByRole("link", { name: "Add your first provider" })).toHaveAttribute("href", "/providers?new=1");
  });

  it("disabling a key from its switch asks for confirmation before PATCHing", async () => {
    render();
    await userEvent.click(screen.getByRole("switch", { name: "Enable key hermes" }));
    expect(mocks.keyMutate).not.toHaveBeenCalled();
    await userEvent.click(await screen.findByRole("button", { name: "Disable key" }));
    expect(mocks.keyMutate).toHaveBeenCalledTimes(1);
    expect(mocks.keyMutate.mock.calls[0]?.[0]).toEqual({ id: "hermes", body: { status: "disabled" } });
  });

  it("enabling a disabled key PATCHes immediately", async () => {
    mocks.keys.mockReturnValue(ok([{ ...KEY("hermes"), status: "disabled" }]));
    render();
    await userEvent.click(screen.getByRole("switch", { name: "Enable key hermes" }));
    expect(mocks.keyMutate.mock.calls[0]?.[0]).toEqual({ id: "hermes", body: { status: "active" } });
  });

  it("offers no switch for revoked keys but keeps one for providers", async () => {
    render();
    await userEvent.click(screen.getByRole("switch", { name: "Show revoked" }));
    await screen.findByText("old-bot");
    expect(screen.queryByRole("switch", { name: "Enable key old-bot" })).not.toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Enable provider anthropic-main" })).toBeChecked();
  });

  it("opens the key drawer with in-flight requests and today's numbers", async () => {
    render();
    await userEvent.click(screen.getByRole("button", { name: /^Key hermes/ }));
    const drawer = await screen.findByRole("dialog");
    expect(within(drawer).getByText("stream · 0s")).toBeInTheDocument();
    expect(within(drawer).getByText("All models")).toBeInTheDocument();
    expect(within(drawer).getByRole("link", { name: /Open key page/ })).toHaveAttribute("href", "/keys/hermes");
  });

  it("opens the provider drawer with its keys", async () => {
    render();
    await userEvent.click(screen.getByRole("button", { name: /^Provider anthropic-main/ }));
    const drawer = await screen.findByRole("dialog");
    expect(within(drawer).getByText("hermes")).toBeInTheDocument();
    expect(within(drawer).getByRole("button", { name: "Test connectivity" })).toBeInTheDocument();
    expect(within(drawer).getByRole("link", { name: /Open provider page/ })).toHaveAttribute("href", "/providers/p1");
  });

  it("closes the drawer on Escape", async () => {
    render();
    await userEvent.click(screen.getByRole("button", { name: /^Key hermes/ }));
    await screen.findByRole("dialog");
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("shows the suspended overlay only while the proxy is suspended", async () => {
    const { unmount } = render();
    expect(screen.queryByText(/Proxy suspended/)).not.toBeInTheDocument();
    unmount();
    mocks.settings.mockReturnValue(ok({ proxy_enabled: false }));
    render();
    expect(screen.getByText("Proxy suspended — all traffic is blocked")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resume proxy" })).toBeInTheDocument();
    // The switches underneath stay reachable.
    expect(screen.getByTestId("flow-suspended-overlay")).toHaveStyle({ pointerEvents: "none" });
  });
});
