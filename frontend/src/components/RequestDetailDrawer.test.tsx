import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import type { components } from "../api/schema";
import { renderWithTheme, stubMatchMedia } from "../test-utils";
import { RequestDetailDrawer } from "./RequestDetailDrawer";
import { RequestTable } from "./RequestTable";

type Row = components["schemas"]["RequestLogOut"];

const row: Row = {
  id: "11111111-2222-3333-4444-555555555555",
  started_at: "2026-12-20T10:00:00Z",
  key_id: "k1",
  key_name: "agent-key",
  provider_id: "p1",
  provider_name: "OpenAI",
  model: "gpt-test",
  endpoint: "/v1/chat/completions",
  stream: true,
  outcome: "success",
  error_code: null,
  http_status: 200,
  upstream_status: 200,
  duration_ms: 1234,
  ttfb_ms: 200,
  input_tokens: 10,
  output_tokens: 20,
  cache_read_tokens: 1,
  cache_write_tokens: 2,
  usage_complete: true,
  estimated_cost: "0.0123",
  client_ip: "10.0.0.5",
};

function Harness() {
  const [selected, setSelected] = useState<Row | null>(null);
  return (
    <>
      <RequestTable requests={[row]} onRowClick={setSelected} />
      <RequestDetailDrawer
        request={selected}
        onClose={() => {
          setSelected(null);
        }}
      />
    </>
  );
}

function dataRow(): HTMLElement {
  return screen.getByText("agent-key").closest("tr") as HTMLElement;
}

describe("RequestTable + RequestDetailDrawer", () => {
  beforeEach(() => {
    stubMatchMedia();
  });
  afterEach(cleanup);

  it("opens on click, shows all fields, closes on Escape and restores focus", async () => {
    const user = userEvent.setup();
    renderWithTheme(<Harness />);
    await user.click(dataRow());
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("10.0.0.5")).toBeInTheDocument();
    expect(within(dialog).getByText("Cache write tokens")).toBeInTheDocument();
    expect(within(dialog).getByText("11111111-2222-3333-4444-555555555555")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(dataRow()).toHaveFocus();
    });
  });

  it("opens with Enter on a focused row", async () => {
    const user = userEvent.setup();
    renderWithTheme(<Harness />);
    dataRow().focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("renders non-interactive rows without onRowClick", () => {
    renderWithTheme(<RequestTable requests={[row]} />);
    const tr = dataRow();
    expect(tr).not.toHaveAttribute("tabindex");
    expect(tr.style.cursor).toBe("");
  });

  it("shows an empty state", () => {
    renderWithTheme(<RequestTable requests={[]} emptyText="Nothing here." />);
    expect(screen.getByText("Nothing here.")).toBeInTheDocument();
  });
});
