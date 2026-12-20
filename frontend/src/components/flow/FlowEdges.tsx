import { useReducedMotion } from "@mantine/hooks";

import type { components } from "../../api/schema";
import type { EntityStatus } from "../ui-helpers";
import { LiveChip } from "./LiveChip";

export type ActiveRequest = components["schemas"]["ActiveRequestOut"];

export interface FlowEdge {
  keyId: string;
  /** SVG path, key (left) -> provider (right), in cluster coordinates. */
  d: string;
  /** Midpoint of the curve (for chips). */
  mid: { x: number; y: number };
  status: EntityStatus;
  live: number;
  /** In-flight requests on this edge (for the live layer's tooltips). */
  requests: readonly ActiveRequest[];
}

interface FlowEdgesProps {
  edges: readonly FlowEdge[];
  width: number;
  height: number;
  /** Provider disabled: every edge is dimmed. */
  providerDisabled: boolean;
}

const MAX_PULSES = 3;
const PULSE_STAGGER = [0, 0.53, 1.07];

/**
 * Decorative edge layer between key nodes and their provider (aria-hidden; all information is in node text).
 * Live edges also get pulses (SVG animateMotion, omitted under reduced motion) and an HTML count chip.
 */
export function FlowEdges({
  edges,
  width,
  height,
  providerDisabled,
}: FlowEdgesProps) {
  const reducedMotion = useReducedMotion();
  if (width === 0 || height === 0) {
    return null;
  }
  const liveEdges = providerDisabled
    ? []
    : edges.filter((edge) => edge.live > 0);
  return (
    <>
      <svg
        aria-hidden="true"
        width={width}
        height={height}
        style={{
          position: "absolute",
          inset: 0,
          pointerEvents: "none",
          overflow: "visible",
          zIndex: 0,
        }}
      >
        {edges.map((edge) => {
          const live = edge.live > 0 && !providerDisabled;
          const inactive = edge.status !== "active" || providerDisabled;
          return (
            <path
              key={edge.keyId}
              d={edge.d}
              fill="none"
              stroke={live ? "var(--dr-flow)" : "var(--dr-border-strong)"}
              strokeOpacity={live ? 1 : inactive ? 0.45 : 0.7}
              strokeWidth={live ? 2.5 : 1.5}
              strokeDasharray={inactive ? "5 5" : undefined}
              strokeLinecap="round"
              data-live={live ? "" : undefined}
            />
          );
        })}
        {!reducedMotion &&
          liveEdges.flatMap((edge) =>
            Array.from({ length: Math.min(edge.live, MAX_PULSES) }, (_, i) => (
              <circle
                key={`${edge.keyId}-${i}`}
                r={4}
                fill="var(--dr-flow)"
                data-pulse=""
              >
                <animateMotion
                  dur="1.6s"
                  begin={`${PULSE_STAGGER[i]}s`}
                  repeatCount="indefinite"
                  path={edge.d}
                />
              </circle>
            )),
          )}
      </svg>
      {liveEdges.map((edge) => (
        <LiveChip
          key={edge.keyId}
          requests={edge.requests}
          count={edge.live}
          x={edge.mid.x}
          y={edge.mid.y}
        />
      ))}
    </>
  );
}
