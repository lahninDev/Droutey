import { ModalsProvider } from "@mantine/modals";
import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../test-utils";
import { KeysPage } from "./KeysPage";

const mocks = vi.hoisted(() => ({ purge: vi.fn(), del: vi.fn() }));
const ok = (data: unknown) => ({ data, isPending: false, isError: false, error: null });
const KEY = (id: string, status: string) => ({
  id, name: id, provider_id: "p1", provider_name: "deepseek-live", key_prefix: `drt_${id}`, status,
  allowed_models: [], expires_at: null, last_used_at: null, revoked_at: status === "revoked" ? "2026-12-20T00:00:00Z" : null,
  rpm_limit: null, max_concurrency: null, daily_request_limit: null, daily_cost_limit: null, monthly_cost_limit: null,
  max_request_seconds: null,
});

vi.mock("../api/queries", () => ({
  useProvidersQuery: () => ok([]),
  useKeysQuery: (filters: { status?: string }) =>
    filters.status === "revoked" ? ok([KEY("old-a", "revoked"), KEY("old-b", "revoked")]) : ok([KEY("chat-demo", "active")]),
  useActiveRequestsQuery: () => ok([]),
  useMetaQuery: () => ok({ public_base_url: null, revoked_key_retention_days: 30 }),
  useCreateKeyMutation: () => ({ mutate: vi.fn(), isPending: false }),
  useDeleteKeyMutation: () => ({ mutate: mocks.del, isPending: false }),
  usePurgeRevokedKeysMutation: () => ({ mutate: mocks.purge, isPending: false }),
}));

function render(url = "/keys") {
  return renderWithTheme(
    <ModalsProvider>
      <MemoryRouter initialEntries={[url]}>
        <KeysPage />
      </MemoryRouter>
    </ModalsProvider>,
  );
}

beforeEach(() => {
  stubMatchMedia();
  mocks.purge.mockReset();
  mocks.del.mockReset();
});
afterEach(() => cleanup());

describe("deleting revoked keys", () => {
  it("offers 'Delete revoked keys' with the count and confirms before purging", async () => {
    render();
    await userEvent.click(screen.getByRole("button", { name: "Delete revoked keys (2)" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete 2 revoked keys?" });
    expect(within(dialog).getByText(/deleted automatically 30 days after revocation/)).toBeInTheDocument();
    expect(mocks.purge).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete revoked keys" }));
    expect(mocks.purge).toHaveBeenCalledTimes(1);
  });

  it("shows a delete button only on revoked rows and confirms before deleting one", async () => {
    render();
    expect(screen.queryByRole("button", { name: "Delete key chat-demo" })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("textbox", { name: "Status" }));
    await userEvent.click(await screen.findByText("Revoked", { selector: "[role=option], [role=option] *" }, { timeout: 3000 }));
    expect(await screen.findByText(/deleted automatically 30 days after revocation/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Delete key old-a" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete key old-a?" });
    expect(mocks.del).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete key" }));
    expect(mocks.del).toHaveBeenCalledWith("old-a", expect.anything());
  });
});
