import { cleanup, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { renderWithTheme, stubMatchMedia } from "../../test-utils";
import { type ActiveRequest, type FlowEdge, FlowEdges } from "./FlowEdges";

const req = (id: string, model: string, stream: boolean, age_ms: number): ActiveRequest => ({
  request_id: id, key_id: "k", key_name: "k", provider_id: "p", model, stream, started_at: "", age_ms,
});
const edge = (keyId: string, live: number, requests: ActiveRequest[] = []): FlowEdge => ({
  keyId, d: "M0 0 C 50 0 50 50 100 50", mid: { x: 50, y: 25 }, status: "active", live, requests,
});
const draw = (edges: FlowEdge[], providerDisabled = false) =>
  renderWithTheme(<FlowEdges edges={edges} width={200} height={100} providerDisabled={providerDisabled} />);

beforeEach(() => stubMatchMedia(false));
afterEach(() => cleanup());

describe("FlowEdges live layer", () => {
  it("shows a chip with count and aria-label", () => {
    draw([edge("a", 2, [req("1", "m1", true, 100), req("2", "m2", false, 200)])]);
    const chip = screen.getByLabelText("2 requests in flight");
    expect(chip).toHaveTextContent("2 live");
    expect(chip).toHaveAttribute("tabindex", "0");
  });

  it("lists model, stream and age in the tooltip on hover and focus", async () => {
    draw([edge("a", 2, [req("1", "claude-x", true, 12400), req("2", "gpt-y", false, 800)])]);
    await userEvent.hover(screen.getByLabelText("2 requests in flight"));
    expect(await screen.findByText("claude-x")).toBeInTheDocument();
    expect(screen.getByText("stream · 12.4 s")).toBeInTheDocument();
    expect(screen.getByText("request · 0.8 s")).toBeInTheDocument();
  });

  it("opens the tooltip on keyboard focus and caps rows at five", async () => {
    const requests = Array.from({ length: 7 }, (_, i) => req(String(i), `model-${i}`, true, 1000));
    draw([edge("a", 7, requests)]);
    await userEvent.tab();
    expect(await screen.findByText("model-0")).toBeInTheDocument();
    expect(screen.queryByText("model-5")).not.toBeInTheDocument();
    expect(screen.getByText("+2 more")).toBeInTheDocument();
  });

  it("renders min(live, 3) pulse dots", () => {
    const { container } = draw([edge("a", 1), edge("b", 5)]);
    expect(container.querySelectorAll("[data-pulse]")).toHaveLength(4);
    expect(container.querySelectorAll("animateMotion")).toHaveLength(0);
  });

  it("omits pulses under reduced motion but keeps the chip", () => {
    stubMatchMedia(true);
    const { container } = draw([edge("a", 2)]);
    expect(container.querySelectorAll("[data-pulse]")).toHaveLength(0);
    expect(screen.getByLabelText("2 requests in flight")).toBeInTheDocument();
  });

  it("shows nothing live for idle edges or a disabled provider", () => {
    const { container, rerender } = draw([edge("a", 0)]);
    expect(container.querySelectorAll("[data-pulse]")).toHaveLength(0);
    expect(screen.queryByText(/live/)).not.toBeInTheDocument();
    rerender(<FlowEdges edges={[edge("a", 2)]} width={200} height={100} providerDisabled />);
    expect(container.querySelectorAll("[data-pulse]")).toHaveLength(0);
    expect(screen.queryByText(/live/)).not.toBeInTheDocument();
  });
});
