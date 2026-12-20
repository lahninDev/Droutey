import { Group, Progress, Stack, Text } from "@mantine/core";

import { formatUsd } from "../format";
import { limitLevel, type LimitLevel } from "./ui-helpers";

interface LimitBarProps {
  label: string;
  /** Money as a decimal string (kind="money") or a count. */
  used: string | number;
  limit: string | number | null | undefined;
  kind?: "money" | "count";
}

const LEVEL_COLOR: Record<LimitLevel, string> = { ok: "oasis", warning: "ochre", exceeded: "ember" };

function display(value: string | number, kind: "money" | "count"): string {
  if (kind === "count") {
    return new Intl.NumberFormat("en-US").format(Number(value));
  }
  return formatUsd(String(value), 2) ?? String(value);
}

/** Usage against a configured limit. Renders nothing when no limit is set. */
export function LimitBar({ label, used, limit, kind = "money" }: LimitBarProps) {
  if (limit === null || limit === undefined) {
    return null;
  }
  // Number() here only sizes the bar; amounts are displayed from the original decimal strings.
  const limitValue = Number(limit);
  const usedValue = Number(used);
  const ratio = limitValue > 0 ? usedValue / limitValue : usedValue > 0 ? 1 : 0;
  const level = limitLevel(ratio);
  const percent = Math.round(ratio * 100);
  return (
    <Stack gap={4}>
      <Group justify="space-between" gap="xs" wrap="nowrap">
        <Text size="sm">{label}</Text>
        <Text size="sm" className="dr-num" c={level === "ok" ? undefined : `var(--dr-${level === "warning" ? "warning" : "danger"})`}>
          {display(used, kind)} / {display(limit, kind)} ({percent}%)
        </Text>
      </Group>
      <Progress
        value={Math.min(percent, 100)}
        color={LEVEL_COLOR[level]}
        size="sm"
        radius="xl"
        aria-label={`${label}: ${percent}% of limit used`}
        data-level={level}
      />
    </Stack>
  );
}
