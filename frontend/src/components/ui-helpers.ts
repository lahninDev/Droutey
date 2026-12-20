/** Pure helpers and lookup tables shared by the design-system components (kept apart for fast refresh). */
import { IconBan, IconCircleCheck, IconCircleMinus, IconClockX } from "@tabler/icons-react";
import type { ComponentType } from "react";

/** Text alternative for the chart (UI_REDESIGN §6, charts need a text equivalent). */
export function describeSeries(
  data: readonly number[],
  formatValue: (value: number) => string = String,
): string {
  if (data.length === 0) {
    return "no data";
  }
  const latest = data[data.length - 1];
  const peak = Math.max(...data);
  return `${data.length} values, latest ${formatValue(latest)}, peak ${formatValue(peak)}`;
}

export interface KpiDelta {
  current: number;
  /** null or 0 hides the delta (nothing meaningful to compare with). */
  previous: number | null;
  /** Whether a rise is good news (requests, success rate) or bad news (spend, errors). */
  goodWhen: "up" | "down";
}

/** Percentage change, or null when there's no usable baseline. */
export function deltaPercent(delta: KpiDelta): number | null {
  if (delta.previous === null || delta.previous === 0) {
    return null;
  }
  return ((delta.current - delta.previous) / Math.abs(delta.previous)) * 100;
}

export type LimitLevel = "ok" | "warning" | "exceeded";

/** < 80 % ok, 80–99 % warning, ≥ 100 % exceeded (UI_REDESIGN §5). */
export function limitLevel(ratio: number): LimitLevel {
  if (ratio >= 1) {
    return "exceeded";
  }
  return ratio >= 0.8 ? "warning" : "ok";
}

export type EntityStatus = "active" | "enabled" | "disabled" | "revoked" | "expired";

interface StatusStyle {
  color: string;
  label: string;
  Icon: ComponentType<{ size?: number; stroke?: number; "aria-hidden"?: boolean }>;
}

/** The single source of the status language for providers and keys (UI_REDESIGN §5). */
export const STATUS_STYLES: Record<EntityStatus, StatusStyle> = {
  active: { color: "leaf", label: "Active", Icon: IconCircleCheck },
  enabled: { color: "leaf", label: "Enabled", Icon: IconCircleCheck },
  disabled: { color: "ochre", label: "Disabled", Icon: IconCircleMinus },
  revoked: { color: "ember", label: "Revoked", Icon: IconBan },
  expired: { color: "ochre", label: "Expired", Icon: IconClockX },
};

export const KIND_LABELS: Record<"openai" | "anthropic", string> = {
  openai: "OpenAI-compatible",
  anthropic: "Anthropic-compatible",
};
