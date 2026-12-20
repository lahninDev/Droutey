import { cleanup, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import type { components } from "../api/schema";
import { renderWithTheme, stubMatchMedia } from "../test-utils";
import { ProviderCard } from "./ProviderCard";

type ProviderOut = components["schemas"]["ProviderOut"];

const provider = {
  id: "11111111-1111-1111-1111-111111111111",
  name: "Primary",
  kind: "anthropic",
  base_url: "https://api.example.test",
  credential_hint: "••••x9Qz",
  enabled: true,
  key_count: 3,
  daily_cost_limit: "10.00",
  monthly_cost_limit: null,
} as ProviderOut;

beforeEach(() => stubMatchMedia());
afterEach(() => cleanup());

describe("ProviderCard", () => {
  it("renders kind badge, status badge, key count, hint and a limit bar", () => {
    renderWithTheme(
      <MemoryRouter>
        <ProviderCard provider={provider} dayCost="2.50" monthCost="9" onToggle={() => undefined} />
      </MemoryRouter>,
    );
    expect(screen.getByText("Anthropic-compatible")).toBeInTheDocument();
    expect(screen.getByText("Enabled")).toBeInTheDocument();
    expect(screen.getByText("3 keys")).toBeInTheDocument();
    expect(screen.getByText("••••x9Qz")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Primary" })).toHaveAttribute("href", `/providers/${provider.id}`);
    expect(screen.getByText("Daily cost")).toBeInTheDocument();
    expect(screen.queryByText("Monthly cost")).toBeNull();
  });

  it("shows the Disabled badge for a disabled provider", () => {
    renderWithTheme(
      <MemoryRouter>
        <ProviderCard
          provider={{ ...provider, enabled: false, key_count: 1 }}
          dayCost={null}
          monthCost={null}
          onToggle={() => undefined}
        />
      </MemoryRouter>,
    );
    expect(screen.getByText("Disabled")).toBeInTheDocument();
    expect(screen.getByText("1 key")).toBeInTheDocument();
  });
});
