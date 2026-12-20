import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SecretReveal } from "./SecretReveal";

Object.defineProperty(window, "matchMedia", {
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  }),
});

const SECRET = "drt_test_secret_value";

function renderReveal(
  props: Partial<React.ComponentProps<typeof SecretReveal>> = {},
) {
  return render(
    <MantineProvider>
      <SecretReveal
        opened
        secret={SECRET}
        keyName="hermes-agent"
        providerKind="openai"
        publicBaseUrl="https://droutey.example.com"
        onClose={vi.fn()}
        {...props}
      />
    </MantineProvider>,
  );
}

describe("SecretReveal", () => {
  const writeText = vi.fn<(text: string) => Promise<void>>();

  beforeEach(() => {
    writeText.mockReset();
    writeText.mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("shows the secret once with a warning and copies it", async () => {
    renderReveal();

    expect(await screen.findByText(SECRET)).toBeInTheDocument();
    expect(screen.getByText(/will not be shown again/i)).toBeInTheDocument();
    expect(screen.getByText("Key created: hermes-agent")).toBeInTheDocument();
    expect(document.body.textContent).toContain(
      `export OPENAI_BASE_URL=https://droutey.example.com/v1`,
    );
    expect(document.body.textContent).toContain(`export OPENAI_API_KEY=${SECRET}`);

    fireEvent.click(screen.getByRole("button", { name: "Copy key" }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(SECRET);
    });
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
  });

  it("uses anthropic env names and falls back to window.location.origin", async () => {
    renderReveal({ providerKind: "anthropic", publicBaseUrl: null });

    expect(await screen.findByText(SECRET)).toBeInTheDocument();
    expect(document.body.textContent).toContain(
      `export ANTHROPIC_BASE_URL=${window.location.origin}`,
    );
    expect(document.body.textContent).toContain(`export ANTHROPIC_API_KEY=${SECRET}`);
  });

  it("removes the secret from the DOM after closing", async () => {
    function Harness() {
      const [secret, setSecret] = useState<string | null>(SECRET);
      return (
        <SecretReveal
          opened={secret !== null}
          secret={secret}
          keyName="hermes-agent"
          providerKind="openai"
          publicBaseUrl="https://droutey.example.com"
          onClose={() => setSecret(null)}
        />
      );
    }

    render(
      <MantineProvider>
        <Harness />
      </MantineProvider>,
    );

    expect(await screen.findByText(SECRET)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "I've copied it" }));
    await waitFor(() => {
      expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
    });
    expect(document.body.textContent).not.toContain(SECRET);
  });
});
