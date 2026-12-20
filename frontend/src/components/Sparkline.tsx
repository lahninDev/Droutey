import { useId } from "react";

import { describeSeries } from "./ui-helpers";

export type SparklineColor = "flow" | "brand" | "success";

const STROKE: Record<SparklineColor, string> = {
  flow: "var(--dr-flow)",
  brand: "var(--dr-brand)",
  success: "var(--dr-success)",
};

interface SparklineProps {
  data: readonly number[];
  /** What the series is, e.g. "Requests per hour, last 24 hours". */
  ariaLabel: string;
  color?: SparklineColor;
  height?: number;
  /** Formats values in the text alternative. */
  formatValue?: (value: number) => string;
}

const WIDTH = 100;
const PAD = 2;

/**
 * Tiny trend line, hand-written SVG (ADR-024). No axes, no tooltips: the KPI value next to it carries the number.
 */
export function Sparkline({ data, ariaLabel, color = "flow", height = 32, formatValue }: SparklineProps) {
  const gradientId = useId();
  const label = `${ariaLabel}: ${describeSeries(data, formatValue)}`;
  const stroke = STROKE[color];

  if (data.length === 0) {
    return (
      <svg role="img" aria-label={label} viewBox={`0 0 ${WIDTH} ${height}`} width="100%" height={height}
        preserveAspectRatio="none">
        <line x1={0} x2={WIDTH} y1={height - PAD} y2={height - PAD} stroke="var(--dr-border-strong)"
          strokeWidth={1.5} strokeDasharray="3 3" vectorEffect="non-scaling-stroke" />
      </svg>
    );
  }

  const min = Math.min(...data);
  const max = Math.max(...data);
  const span = max - min;
  const step = data.length > 1 ? WIDTH / (data.length - 1) : 0;
  const y = (value: number) =>
    span === 0 ? height / 2 : PAD + (1 - (value - min) / span) * (height - PAD * 2);
  const points = data.length === 1
    ? [[0, y(data[0])], [WIDTH, y(data[0])]]
    : data.map((value, index) => [index * step, y(value)]);

  const line = points.map(([px, py], index) => `${index === 0 ? "M" : "L"}${px.toFixed(2)},${py.toFixed(2)}`).join(" ");
  const area = `${line} L${WIDTH},${height} L0,${height} Z`;

  return (
    <svg role="img" aria-label={label} viewBox={`0 0 ${WIDTH} ${height}`} width="100%" height={height}
      preserveAspectRatio="none" style={{ display: "block", overflow: "visible" }}>
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor={stroke} stopOpacity={0.22} />
          <stop offset="1" stopColor={stroke} stopOpacity={0} />
        </linearGradient>
      </defs>
      <path d={area} fill={`url(#${gradientId})`} stroke="none" />
      <path d={line} fill="none" stroke={stroke} strokeWidth={1.75} strokeLinejoin="round" strokeLinecap="round"
        vectorEffect="non-scaling-stroke" />
    </svg>
  );
}
