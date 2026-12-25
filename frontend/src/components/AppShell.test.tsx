import { localStorageColorSchemeManager, MantineProvider } from "@mantine/core";
import { ModalsProvider } from "@mantine/modals";
import { Notifications } from "@mantine/notifications";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { stubMatchMedia } from "../test-utils";
import { cssVariablesResolver, theme } from "../theme";
import { AppShell } from "./AppShell";

const fetchControl = vi.hoisted(() => {
  const NativeRequest = globalThis.Request;
  const state = { proxyEnabled: true, calls: [] as Array<{ method: string; path: string }> };

  function RelativeRequest(input: RequestInfo | URL, init?: RequestInit): Request {
    const absolute = typeof input === "string" && input.startsWith("/") ? `http://localhost${input}` : input;
    return new NativeRequest(absolute, init);
  }
  const json = (body: unknown, status = 200) =>
    new Response(status === 204 ? null : JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });

  vi.stubGlobal("Request", RelativeRequest);
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof NativeRequest ? input : new NativeRequest(input, init);
    const path = new URL(request.url).pathname;
    state.calls.push({ method: request.method, path });
    if (path === "/api/v1/settings") {
      return json({ proxy_enabled: state.proxyEnabled, updated_at: "2026-12-20T00:00:00Z", aborted_requests: 0 });
    }
    if (path === "/api/v1/meta") {
      return json({
        version: "0.2.0",
        public_base_url: null,
        proxy_enabled: state.proxyEnabled,
        dropped_usage_records: 0,
        log_retention_days: 30,
      });
    }
    if (path === "/api/v1/auth/logout") {
      return json(null, 204);
    }
    return json({ error: { code: "not_found", message: "Not found" } }, 404);
  });
  return state;
});

function renderShell(path: string) {
  const router = createMemoryRouter(
    [
      { path: "/login", element: <p>Login page</p> },
      {
        path: "/",
        element: <AppShell />,
        children: [
          { index: true, element: <p>Dashboard content</p> },
          { path: "keys", element: <p>Keys content</p> },
          { path: "settings", element: <p>Settings content</p> },
        ],
      },
    ],
    { initialEntries: [path] },
  );
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <MantineProvider
      theme={theme}
      cssVariablesResolver={cssVariablesResolver}
      colorSchemeManager={localStorageColorSchemeManager({ key: "droutey-color-scheme" })}
    >
      <Notifications />
      <ModalsProvider>
        <QueryClientProvider client={queryClient}>
          <RouterProvider router={router} />
        </QueryClientProvider>
      </ModalsProvider>
    </MantineProvider>,
  );
  return router;
}

beforeEach(() => {
  stubMatchMedia(false);
  fetchControl.proxyEnabled = true;
  fetchControl.calls.length = 0;
});
afterEach(() => cleanup());

describe("AppShell", () => {
  it("marks the current route in the navigation", async () => {
    renderShell("/keys");
    const nav = screen.getByRole("navigation", { name: "Main" });
    const keys = within(nav).getByRole("link", { name: "Keys" });
    expect(keys).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: "Dashboard" })).not.toHaveAttribute("aria-current");
    expect(await screen.findByText("Keys content")).toBeInTheDocument();
  });

  it("shows the active status pill and a suspend button when the proxy is enabled", async () => {
    renderShell("/");
    expect(await screen.findByText("Proxy active")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Suspend proxy" })).toBeEnabled();
    expect(screen.queryByText(/all proxy requests are rejected/i)).not.toBeInTheDocument();
  });

  it("shows the suspended banner and pill on every page when the proxy is suspended", async () => {
    fetchControl.proxyEnabled = false;
    renderShell("/keys");
    expect(await screen.findByText("Proxy suspended")).toBeInTheDocument();
    expect(await screen.findByText(/all proxy requests are rejected/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resume now" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resume proxy" })).toBeInTheDocument();
  });

  it("logs out from the admin menu and navigates to the login page", async () => {
    const user = userEvent.setup();
    const router = renderShell("/");
    await user.click(screen.getByRole("button", { name: "Admin menu" }));
    const logoutItem = await screen.findByText("Log out", {}, { timeout: 3000 });
    await user.click(logoutItem);
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    expect(fetchControl.calls.some((c) => c.method === "POST" && c.path === "/api/v1/auth/logout")).toBe(true);
  });

  it("shows the version from /api/v1/meta", async () => {
    renderShell("/");
    expect(await screen.findByText("v0.2.0")).toBeInTheDocument();
  });
});
