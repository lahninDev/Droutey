import { cleanup, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../test-utils";
import { ActivityPage } from "./ActivityPage";

const mocks = vi.hoisted(() => ({ requests: vi.fn(), audit: vi.fn(), summary: vi.fn(), keys: vi.fn(), providers: vi.fn() }));

vi.mock("../api/queries", () => ({
  useRequestsQuery: mocks.requests,
  useAuditEventsQuery: mocks.audit,
  useUsageSummaryQuery: mocks.summary,
  useKeysQuery: mocks.keys,
  useProvidersQuery: mocks.providers,
}));

const done = (data: unknown) => ({ data, isPending: false, isError: false, error: null, hasNextPage: false });

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname + location.search}</output>;
}

function renderAt(url: string) {
  return renderWithTheme(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route
          path="/activity"
          element={
            <>
              <ActivityPage />
              <LocationProbe />
            </>
          }
        />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  stubMatchMedia();
  mocks.keys.mockReturnValue(done([{ id: "0123456789abcdef", name: "hermes-agent" }]));
  mocks.providers.mockReturnValue(done([]));
  mocks.requests.mockReturnValue(done({ pages: [{ items: [], next_cursor: null }] }));
  mocks.summary.mockReturnValue(
    done({ by_key: [{ key_id: "k1", key_name: "hermes-agent" }], by_provider: [] }),
  );
  mocks.audit.mockReturnValue(
    done({
      pages: [
        {
          items: [
            {
              id: "e1",
              at: "2026-12-20T10:00:00.000Z",
              actor: "admin",
              action: "key.disabled",
              target_type: "key",
              target_id: "0123456789abcdef",
              details: { fields: ["status"] },
            },
          ],
          next_cursor: null,
        },
      ],
    }),
  );
});
afterEach(() => cleanup());

describe("ActivityPage", () => {
  it("shows the request log by default and applies the key filter from the URL", () => {
    renderAt("/activity?key_id=k1");
    expect(screen.getByRole("tab", { name: "Requests" })).toHaveAttribute("aria-selected", "true");
    expect(mocks.requests).toHaveBeenCalledWith(expect.objectContaining({ key_id: "k1" }));
  });

  it("opens the audit log tab from ?tab=audit and renders action badges", () => {
    renderAt("/activity?tab=audit");
    expect(screen.getByRole("tab", { name: "Audit log" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("key")).toBeInTheDocument();
    expect(screen.getByText("disabled")).toBeInTheDocument();
    // Target shown by name, with the id kept in the title.
    expect(screen.getAllByText("hermes-agent").at(-1)).toHaveAttribute("title", "0123456789abcdef");
  });

  it("switching tabs updates the URL", async () => {
    renderAt("/activity");
    await userEvent.click(screen.getByRole("tab", { name: "Audit log" }));
    expect(screen.getByTestId("location")).toHaveTextContent("/activity?tab=audit");
  });
});
