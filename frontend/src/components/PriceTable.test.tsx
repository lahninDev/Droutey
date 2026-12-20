import { MantineProvider } from "@mantine/core";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentProps } from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { PriceForm, type PriceFormSubmitValues } from "./PriceTable";

function renderPriceForm(
  props: Partial<ComponentProps<typeof PriceForm>> = {},
) {
  const onSubmit = vi.fn<(values: PriceFormSubmitValues) => void>();
  const result = render(
    <MantineProvider>
      <PriceForm onSubmit={onSubmit} {...props} />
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

describe("PriceForm", () => {
  it("requires model pattern, input price and output price", async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderPriceForm();

    await user.click(screen.getByRole("button", { name: "Save price" }));

    expect(await screen.findByText("Model pattern is required.")).toBeInTheDocument();
    expect(screen.getAllByText("This field is required.")).toHaveLength(2);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("validates decimal money values", async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderPriceForm();

    await user.type(screen.getByLabelText("Model pattern"), "claude-sonnet-4-*");
    await user.type(screen.getByLabelText("Input price (USD / 1M tokens)"), "1.1234567");
    await user.type(screen.getByLabelText("Output price (USD / 1M tokens)"), "-1");
    await user.type(screen.getByLabelText("Cache read price (USD / 1M tokens)"), "abc");
    await user.click(screen.getByRole("button", { name: "Save price" }));

    expect(
      await screen.findAllByText(
        "Enter a non-negative USD amount with up to 6 decimal places.",
      ),
    ).toHaveLength(3);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("submits trimmed values and converts empty cache fields to null", async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderPriceForm();

    await user.type(screen.getByLabelText("Model pattern"), " claude-sonnet-4-* ");
    await user.type(screen.getByLabelText("Input price (USD / 1M tokens)"), "3");
    await user.type(screen.getByLabelText("Output price (USD / 1M tokens)"), "15.5");
    await user.type(screen.getByLabelText("Cache read price (USD / 1M tokens)"), "0.3");
    await user.click(screen.getByRole("button", { name: "Save price" }));

    await waitFor(() =>
      expect(onSubmit).toHaveBeenCalledWith({
        model_pattern: "claude-sonnet-4-*",
        input_per_mtok: "3",
        output_per_mtok: "15.5",
        cache_read_per_mtok: "0.3",
        cache_write_per_mtok: null,
      }),
    );
  });

  it("prefills edit values and clears nullable cache fields", async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderPriceForm({
      initialValues: {
        model_pattern: "claude-sonnet-4-*",
        input_per_mtok: "3.000000",
        output_per_mtok: "15.000000",
        cache_read_per_mtok: "0.300000",
        cache_write_per_mtok: null,
      },
      submitLabel: "Save price",
    });

    expect(screen.getByLabelText("Model pattern")).toHaveValue("claude-sonnet-4-*");
    expect(screen.getByLabelText("Input price (USD / 1M tokens)")).toHaveValue("3.000000");
    expect(screen.getByLabelText("Cache write price (USD / 1M tokens)")).toHaveValue("");

    await user.clear(screen.getByLabelText("Cache read price (USD / 1M tokens)"));
    await user.click(screen.getByRole("button", { name: "Save price" }));

    await waitFor(() =>
      expect(onSubmit).toHaveBeenCalledWith({
        model_pattern: "claude-sonnet-4-*",
        input_per_mtok: "3.000000",
        output_per_mtok: "15.000000",
        cache_read_per_mtok: null,
        cache_write_per_mtok: null,
      }),
    );
  });
});
