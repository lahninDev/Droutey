import { MantineProvider } from "@mantine/core";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentProps } from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { ProviderForm, type ProviderFormSubmitValues } from "./ProviderForm";

function renderForm(
  props: Partial<ComponentProps<typeof ProviderForm>> = {},
) {
  const onSubmit = vi.fn<(values: ProviderFormSubmitValues) => void>();
  const result = render(
    <MantineProvider>
      <ProviderForm mode="create" onSubmit={onSubmit} {...props} />
    </MantineProvider>,
  );
  return { ...result, onSubmit };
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

describe("ProviderForm", () => {
  it("applies a provider template to name, kind and base URL", async () => {
    const user = userEvent.setup();
    const templates: NonNullable<ComponentProps<typeof ProviderForm>["templates"]> = [
      {
        id: "deepseek",
        name: "DeepSeek",
        kind: "openai",
        base_url: "https://api.deepseek.com/v1",
        docs_url: "https://api-docs.deepseek.com/quick_start/pricing",
        models: [
          {
            id: "deepseek-v4-flash",
            name: "DeepSeek V4 Flash",
            input_per_mtok: "0.150000",
            output_per_mtok: "0.600000",
            cache_read_per_mtok: "0.003000",
            cache_write_per_mtok: null,
            context_window: 1048576,
            max_output_tokens: 393216,
          },
        ],
      },
    ];
    renderForm({
      templates,
      templateNotice: "Templates are a static snapshot from models.dev.",
    });

    expect(
      screen.getByText("Templates are a static snapshot from models.dev."),
    ).toBeInTheDocument();
    await user.click(screen.getByPlaceholderText("Choose a provider preset"));
    await user.click(await screen.findByText("DeepSeek (openai)"));

    expect(screen.getByLabelText("Name")).toHaveValue("deepseek");
    expect(screen.getByLabelText("Base URL")).toHaveValue("https://api.deepseek.com/v1");
  });

  it("shows kind-specific base URL examples", () => {
    const { unmount } = renderForm();

    expect(screen.getByLabelText("Base URL")).toHaveAttribute(
      "placeholder",
      "https://api.openai.com/v1",
    );
    expect(screen.getByText(/https:\/\/openrouter\.ai\/api\/v1/)).toBeInTheDocument();

    unmount();
    renderForm({ initialValues: { kind: "anthropic" } });

    expect(screen.getByLabelText("Base URL")).toHaveAttribute(
      "placeholder",
      "https://api.anthropic.com",
    );
    expect(screen.getByText(/Do not include \/v1/)).toBeInTheDocument();
  });

  it("validates required create fields", async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderForm();

    await user.click(screen.getByRole("button", { name: "Create provider" }));

    expect(await screen.findByText("Name is required.")).toBeInTheDocument();
    expect(screen.getByText("Base URL is required.")).toBeInTheDocument();
    expect(screen.getByText("Credential is required.")).toBeInTheDocument();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("submits normalized create values with the credential in a password input", async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderForm();

    const credential = screen.getByLabelText("Credential");
    expect(credential).toHaveAttribute("type", "password");
    await user.type(screen.getByLabelText("Name"), "openai-main");
    await user.type(screen.getByLabelText("Base URL"), "https://api.openai.com/v1/");
    await user.type(credential, "sk-upstream-secret");
    await user.type(screen.getByLabelText("Daily cost limit (USD)"), "5");
    await user.type(screen.getByLabelText("Monthly cost limit (USD)"), "1.250000");
    await user.click(screen.getByRole("button", { name: "Create provider" }));

    await waitFor(() =>
      expect(onSubmit).toHaveBeenCalledWith({
        name: "openai-main",
        kind: "openai",
        base_url: "https://api.openai.com/v1",
        credential: "sk-upstream-secret",
        daily_cost_limit: "5",
        monthly_cost_limit: "1.250000",
      }),
    );
  });

  it("rejects invalid base URLs and money values", async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderForm();

    await user.type(screen.getByLabelText("Name"), "openai-main");
    await user.type(screen.getByLabelText("Base URL"), "https://user:pass@example.com");
    await user.type(screen.getByLabelText("Credential"), "sk-upstream-secret");
    await user.type(screen.getByLabelText("Daily cost limit (USD)"), "1.1234567");
    await user.type(screen.getByLabelText("Monthly cost limit (USD)"), "-2");
    await user.click(screen.getByRole("button", { name: "Create provider" }));

    expect(await screen.findByText("Base URL must not include user information.")).toBeInTheDocument();
    expect(
      screen.getAllByText("Enter a non-negative USD amount with up to 6 decimal places."),
    ).toHaveLength(2);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("renders edit values without a credential field and converts empty limits to null", async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderForm({
      mode: "edit",
      initialValues: {
        name: "anthropic-main",
        kind: "anthropic",
        base_url: "https://api.anthropic.com",
        daily_cost_limit: "5.000000",
        monthly_cost_limit: null,
      },
      submitLabel: "Save changes",
    });

    expect(screen.getByLabelText("Name")).toHaveValue("anthropic-main");
    expect(screen.getByLabelText("Base URL")).toHaveValue("https://api.anthropic.com");
    expect(screen.getByLabelText("Daily cost limit (USD)")).toHaveValue("5.00"); // trailing zeros trimmed for display
    expect(screen.getByLabelText("Monthly cost limit (USD)")).toHaveValue("");
    expect(screen.queryByLabelText("Kind")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Credential")).not.toBeInTheDocument();

    await user.clear(screen.getByLabelText("Daily cost limit (USD)"));
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() =>
      expect(onSubmit).toHaveBeenCalledWith({
        name: "anthropic-main",
        kind: "anthropic",
        base_url: "https://api.anthropic.com",
        credential: "",
        daily_cost_limit: null,
        monthly_cost_limit: null,
      }),
    );
  });

  it("shows server error messages", () => {
    renderForm({ errorMessage: "A provider with this name already exists." });
    expect(screen.getByText("A provider with this name already exists.")).toBeInTheDocument();
  });
});
