import { MantineProvider, localStorageColorSchemeManager } from "@mantine/core";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { stubMatchMedia } from "../test-utils";
import { cssVariablesResolver, theme } from "../theme";
import { COLOR_SCHEME_STORAGE_KEY, ColorSchemeToggle } from "./ColorSchemeToggle";

beforeEach(() => {
  stubMatchMedia(false);
  window.localStorage.clear();
});
afterEach(() => cleanup());

describe("ColorSchemeToggle", () => {
  it("switches between light and dark and persists the choice", async () => {
    const user = userEvent.setup();
    render(
      <MantineProvider
        theme={theme}
        cssVariablesResolver={cssVariablesResolver}
        colorSchemeManager={localStorageColorSchemeManager({ key: COLOR_SCHEME_STORAGE_KEY })}
        defaultColorScheme="light"
      >
        <ColorSchemeToggle />
      </MantineProvider>,
    );

    await user.click(await screen.findByRole("button", { name: "Switch to dark theme" }));
    expect(await screen.findByRole("button", { name: "Switch to light theme" })).toBeInTheDocument();
    expect(document.documentElement).toHaveAttribute("data-mantine-color-scheme", "dark");
    expect(window.localStorage.getItem(COLOR_SCHEME_STORAGE_KEY)).toBe("dark");

    await user.click(screen.getByRole("button", { name: "Switch to light theme" }));
    expect(await screen.findByRole("button", { name: "Switch to dark theme" })).toBeInTheDocument();
    expect(window.localStorage.getItem(COLOR_SCHEME_STORAGE_KEY)).toBe("light");
  });
});
