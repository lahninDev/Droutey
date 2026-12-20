import { cleanup, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../test-utils";
import { StatusBadge } from "./StatusBadge";
import { STATUS_STYLES, type EntityStatus } from "./ui-helpers";
import { OutcomeBadge } from "./OutcomeBadge";

beforeEach(() => stubMatchMedia());
afterEach(() => cleanup());

describe("StatusBadge", () => {
  it.each(Object.keys(STATUS_STYLES) as EntityStatus[])("renders icon and text for %s", (status) => {
    const { container } = renderWithTheme(<StatusBadge status={status} />);
    expect(screen.getByText(STATUS_STYLES[status].label)).toBeInTheDocument();
    expect(container.querySelector("svg")).not.toBeNull();
  });
});

describe("OutcomeBadge", () => {
  it("keeps human labels and adds an icon", () => {
    const { container } = renderWithTheme(<OutcomeBadge outcome="upstream_timeout" />);
    expect(screen.getByText("Upstream timeout")).toBeInTheDocument();
    expect(container.querySelector("svg")).not.toBeNull();
  });

  it("falls back for unknown outcomes", () => {
    renderWithTheme(<OutcomeBadge outcome="brand_new_outcome" />);
    expect(screen.getByText("brand new outcome")).toBeInTheDocument();
  });
});
