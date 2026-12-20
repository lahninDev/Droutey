import { cleanup, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../test-utils";
import { ProvidersPage } from "./ProvidersPage";

vi.mock("../api/queries", () => {
  const idle = { isPending: false, isError: false, data: undefined };
  return {
    useProvidersQuery: () => ({ ...idle, data: [] }),
    useTemplatesQuery: () => ({ ...idle, data: { providers: [], stale_notice: "Static snapshot." } }),
    useUsageSummaryQuery: () => idle,
    useCreateProviderMutation: () => ({ isPending: false, mutateAsync: vi.fn() }),
    useUpdateProviderMutation: () => ({ isPending: false, mutate: vi.fn() }),
    useRefreshTemplatesMutation: () => ({ isPending: false, mutate: vi.fn() }),
  };
});

beforeAll(() => {
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
});
beforeEach(() => stubMatchMedia());
afterEach(() => cleanup());

describe("ProvidersPage", () => {
  it("empty state CTA opens the create modal; templates disclaimer is visible", async () => {
    renderWithTheme(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ProvidersPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    // Compact notice; the full disclaimer is the accessible name of the notice (and its tooltip).
    expect(screen.getByText(/prices may differ/)).toBeInTheDocument();
    expect(screen.getByLabelText("Static snapshot.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Add your first provider" }));
    expect(await screen.findByRole("dialog", { name: "New provider" })).toBeInTheDocument();
  });
});
