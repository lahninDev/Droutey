import { MantineProvider } from "@mantine/core";
import { ModalsProvider } from "@mantine/modals";
import { Notifications } from "@mantine/notifications";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { KillSwitch } from "./KillSwitch";

interface RecordedRequest {
  method: string;
  path: string;
  body: unknown;
}

type FetchHandler = (method: string, body: unknown) => Response | Promise<Response>;

const fetchControl = vi.hoisted(() => {
  const NativeRequest = globalThis.Request;
  const recorded: Array<{ method: string; path: string; body: unknown }> = [];
  let handler: (method: string, body: unknown) => Response | Promise<Response> = () => {
    throw new Error("No fetch handler installed.");
  };

  function RelativeRequest(input: RequestInfo | URL, init?: RequestInit): Request {
    const absoluteInput =
      typeof input === "string" && input.startsWith("/") ? `http://localhost${input}` : input;
    return new NativeRequest(absoluteInput, init);
  }

  vi.stubGlobal("Request", RelativeRequest);
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof NativeRequest ? input : new NativeRequest(input, init);
    const path = new URL(request.url).pathname;
    let body: unknown;
    if (request.method !== "GET" && request.method !== "HEAD") {
      const text = await request.text();
      body = text === "" ? undefined : (JSON.parse(text) as unknown);
    }
    recorded.push({ method: request.method, path, body });
    return handler(request.method, body);
  });

  return {
    recorded,
    setHandler(nextHandler: (method: string, body: unknown) => Response | Promise<Response>) {
      handler = nextHandler;
    },
  };
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function installFetch(handler: FetchHandler): RecordedRequest[] {
  fetchControl.recorded.length = 0;
  fetchControl.setHandler(handler);
  return fetchControl.recorded;
}

function renderKillSwitch() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <MantineProvider>
      <Notifications />
      <ModalsProvider>
        <QueryClientProvider client={queryClient}>
          <KillSwitch />
        </QueryClientProvider>
      </ModalsProvider>
    </MantineProvider>,
  );
}

beforeEach(() => {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("KillSwitch", () => {
  it("requires confirmation before suspending and reports aborted requests", async () => {
    const requests = installFetch((method, body) => {
      if (method === "GET") {
        return jsonResponse({
          proxy_enabled: true,
          updated_at: "2026-12-20T00:00:00Z",
          aborted_requests: 0,
        });
      }
      const update = body as { proxy_enabled: boolean };
      return jsonResponse({
        proxy_enabled: update.proxy_enabled,
        updated_at: "2026-12-20T00:00:01Z",
        aborted_requests: 2,
      });
    });

    const user = userEvent.setup();
    renderKillSwitch();

    const suspendButton = await screen.findByRole("button", { name: "Suspend proxy" });
    await user.click(suspendButton);

    expect(
      await screen.findByText(/all in-flight requests will be aborted/i),
    ).toBeInTheDocument();
    expect(requests.some((request) => request.method === "PATCH")).toBe(false);

    await user.click(screen.getByRole("button", { name: "Suspend" }));

    await waitFor(() => {
      expect(requests.some((request) => request.method === "PATCH")).toBe(true);
    });
    const patch = requests.find((request) => request.method === "PATCH");
    expect(patch?.path).toBe("/api/v1/settings");
    expect(patch?.body).toEqual({ proxy_enabled: false });
    expect(
      await screen.findByText(/Proxy suspended\. 2 in-flight requests aborted\./),
    ).toBeInTheDocument();
  });

  it("resumes immediately without confirmation", async () => {
    const requests = installFetch((method, body) => {
      if (method === "GET") {
        return jsonResponse({
          proxy_enabled: false,
          updated_at: "2026-12-20T00:00:00Z",
          aborted_requests: 0,
        });
      }
      const update = body as { proxy_enabled: boolean };
      return jsonResponse({
        proxy_enabled: update.proxy_enabled,
        updated_at: "2026-12-20T00:00:01Z",
        aborted_requests: 0,
      });
    });

    const user = userEvent.setup();
    renderKillSwitch();

    const resumeButton = await screen.findByRole("button", { name: "Resume proxy" });
    await user.click(resumeButton);

    await waitFor(() => {
      expect(requests.some((request) => request.method === "PATCH")).toBe(true);
    });
    const patch = requests.find((request) => request.method === "PATCH");
    expect(patch?.body).toEqual({ proxy_enabled: true });
    expect(screen.queryByText(/all in-flight requests will be aborted/i)).not.toBeInTheDocument();
    expect(await screen.findByText("Proxy resumed.")).toBeInTheDocument();
  });

  it("shows an error notification when the mutation fails", async () => {
    const requests = installFetch((method) => {
      if (method === "GET") {
        return jsonResponse({
          proxy_enabled: true,
          updated_at: "2026-12-20T00:00:00Z",
          aborted_requests: 0,
        });
      }
      return jsonResponse(
        { error: { code: "internal_error", message: "Database unavailable." } },
        500,
      );
    });

    const user = userEvent.setup();
    renderKillSwitch();

    await user.click(await screen.findByRole("button", { name: "Suspend proxy" }));
    await user.click(await screen.findByRole("button", { name: "Suspend" }));

    await waitFor(() => {
      expect(requests.some((request) => request.method === "PATCH")).toBe(true);
    });
    expect(await screen.findByText("Database unavailable.")).toBeInTheDocument();
  });
});
