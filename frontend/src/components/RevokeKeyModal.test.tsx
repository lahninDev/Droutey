import { MantineProvider } from "@mantine/core";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RevokeKeyModal } from "./RevokeKeyModal";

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

function renderModal(props: Partial<React.ComponentProps<typeof RevokeKeyModal>> = {}) {
  return render(
    <MantineProvider>
      <RevokeKeyModal
        opened
        keyName="hermes-agent"
        onClose={vi.fn()}
        onConfirm={vi.fn()}
        {...props}
      />
    </MantineProvider>,
  );
}

describe("RevokeKeyModal", () => {
  afterEach(() => {
    cleanup();
  });

  it("requires typing the exact key name before confirming", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    renderModal({ onConfirm });

    const input = await screen.findByRole("textbox");
    const confirmButton = screen.getByRole("button", { name: "Revoke key" });
    expect(confirmButton).toBeDisabled();
    expect(screen.getByText(/is permanent/i)).toBeInTheDocument();

    await user.type(input, "hermes");
    expect(confirmButton).toBeDisabled();

    await user.type(input, "-agent");
    expect(confirmButton).toBeEnabled();

    await user.click(confirmButton);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("shows an error, disables confirmation while loading, and closes", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    renderModal({
      onClose,
      loading: true,
      errorMessage: "Could not revoke key.",
    });

    expect(await screen.findByText("Could not revoke key.")).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Revoke key" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("clears the typed confirmation when reopened", async () => {
    const user = userEvent.setup();
    const { rerender } = renderModal();

    const input = await screen.findByRole("textbox");
    await user.type(input, "hermes-agent");
    expect(input).toHaveValue("hermes-agent");
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    rerender(
      <MantineProvider>
        <RevokeKeyModal
          opened={false}
          keyName="hermes-agent"
          onClose={vi.fn()}
          onConfirm={vi.fn()}
        />
      </MantineProvider>,
    );
    rerender(
      <MantineProvider>
        <RevokeKeyModal
          opened
          keyName="hermes-agent"
          onClose={vi.fn()}
          onConfirm={vi.fn()}
        />
      </MantineProvider>,
    );

    expect(await screen.findByRole("textbox")).toHaveValue("");
  });
});
