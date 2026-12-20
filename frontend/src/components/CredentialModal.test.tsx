import { MantineProvider } from "@mantine/core";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/client";
import { CredentialModal } from "./CredentialModal";

function renderModal(onSubmit: (credential: string) => Promise<void>) {
  const onClose = vi.fn();
  const result = render(
    <MantineProvider>
      <CredentialModal opened onClose={onClose} onSubmit={onSubmit} />
    </MantineProvider>,
  );
  return { ...result, onClose };
}

afterEach(() => {
  cleanup();
});

beforeAll(() => {
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => undefined,
      removeListener: () => undefined,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      dispatchEvent: () => false,
    }),
  });
});

describe("CredentialModal", () => {
  it("never prefills the password input and clears it after closing", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn(async () => {});
    const { rerender, onClose } = renderModal(onSubmit);

    const input = screen.getByLabelText("New credential");
    expect(input).toHaveAttribute("type", "password");
    expect(input).toHaveValue("");

    await user.type(input, "sk-upstream-secret");
    await user.click(screen.getByRole("button", { name: "Replace credential" }));

    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith("sk-upstream-secret"));
    await waitFor(() => expect(onClose).toHaveBeenCalled());

    rerender(
      <MantineProvider>
        <CredentialModal opened={false} onClose={onClose} onSubmit={onSubmit} />
      </MantineProvider>,
    );
    rerender(
      <MantineProvider>
        <CredentialModal opened onClose={onClose} onSubmit={onSubmit} />
      </MantineProvider>,
    );

    expect(screen.getByLabelText("New credential")).toHaveValue("");
  });

  it("requires a credential before submitting", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn(async () => {});
    renderModal(onSubmit);

    await user.click(screen.getByRole("button", { name: "Replace credential" }));

    expect(await screen.findByText("Credential is required.")).toBeInTheDocument();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("shows the API error without closing or exposing the credential", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn(async () => {
      throw new ApiError(500, { code: "internal_error", message: "Credential update failed." });
    });
    const { onClose } = renderModal(onSubmit);

    await user.type(screen.getByLabelText("New credential"), "sk-upstream-secret");
    await user.click(screen.getByRole("button", { name: "Replace credential" }));

    expect(await screen.findByText("Credential update failed.")).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.queryByText("sk-upstream-secret")).not.toBeInTheDocument();
  });

  it("closes and clears the credential when cancelled", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn(async () => {});
    const { rerender, onClose } = renderModal(onSubmit);

    await user.type(screen.getByLabelText("New credential"), "sk-upstream-secret");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalled();

    rerender(
      <MantineProvider>
        <CredentialModal opened={false} onClose={onClose} onSubmit={onSubmit} />
      </MantineProvider>,
    );
    rerender(
      <MantineProvider>
        <CredentialModal opened onClose={onClose} onSubmit={onSubmit} />
      </MantineProvider>,
    );

    expect(screen.getByLabelText("New credential")).toHaveValue("");
  });
});
