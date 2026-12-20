import { MantineProvider } from "@mantine/core";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { stubMatchMedia } from "../test-utils";
import { cssVariablesResolver, theme } from "../theme";
import { LoginPage } from "./LoginPage";

const NativeRequest = globalThis.Request;
vi.stubGlobal("Request", function RelativeRequest(input: RequestInfo | URL, init?: RequestInit) {
  const absolute = typeof input === "string" && input.startsWith("/") ? `http://localhost${input}` : input;
  return new NativeRequest(absolute, init);
});

function renderLogin() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { mutations: { retry: false } } })}>
      <MantineProvider theme={theme} cssVariablesResolver={cssVariablesResolver}>
        <MemoryRouter>
          <LoginPage />
        </MemoryRouter>
      </MantineProvider>
    </QueryClientProvider>,
  );
}

describe("LoginPage", () => {
  beforeEach(() => {
    stubMatchMedia();
    vi.stubGlobal("fetch", async () =>
      new Response(JSON.stringify({ error: { code: "invalid_credentials", message: "Invalid password." } }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      }),
    );
  });
  afterEach(cleanup);

  it("toggles password visibility and keeps autocomplete", async () => {
    const user = userEvent.setup();
    renderLogin();
    const field = screen.getByLabelText("Admin password");
    expect(field).toHaveAttribute("type", "password");
    expect(field).toHaveAttribute("autocomplete", "current-password");
    await user.type(field, "hunter2");
    await user.click(screen.getByRole("button", { name: "Show password" }));
    expect(screen.getByLabelText("Admin password")).toHaveAttribute("type", "text");
  });

  it("shows the error inline after a failed login", async () => {
    const user = userEvent.setup();
    renderLogin();
    await user.type(screen.getByLabelText("Admin password"), "wrong");
    await user.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByText(/invalid|failed/i)).toBeInTheDocument();
  });

  it("requires a password", async () => {
    const user = userEvent.setup();
    renderLogin();
    await user.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByText("Password is required.")).toBeInTheDocument();
  });
});
