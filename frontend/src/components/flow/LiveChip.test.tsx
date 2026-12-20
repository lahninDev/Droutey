import userEvent from "@testing-library/user-event";
import { cleanup, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../../test-utils";
import { LiveChip } from "./LiveChip";

beforeEach(() => stubMatchMedia(false));
afterEach(() => cleanup());

describe("LiveChip", () => {
  it("formats ages in seconds, never negative", async () => {
    renderWithTheme(
      <LiveChip
        requests={[
          {
            request_id: "1",
            key_id: "k",
            key_name: "k",
            provider_id: "p",
            model: null,
            stream: false,
            started_at: "",
            age_ms: -5,
          },
        ]}
        count={1}
        x={1}
        y={1}
      />,
    );
    await userEvent.hover(screen.getByLabelText("1 request in flight"));
    expect(await screen.findByText("request · 0.0 s")).toBeInTheDocument();
    expect(screen.getByText("unknown model")).toBeInTheDocument();
  });

  it("uses singular wording for one request", () => {
    renderWithTheme(<LiveChip requests={[]} count={1} x={10} y={10} />);
    expect(screen.getByLabelText("1 request in flight")).toHaveTextContent(
      "1 live",
    );
  });
});
