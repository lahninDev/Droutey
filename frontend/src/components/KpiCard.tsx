import { Card, Group, Skeleton, Stack, Text, VisuallyHidden } from "@mantine/core";
import { IconArrowDownRight, IconArrowUpRight } from "@tabler/icons-react";
import type { ReactNode } from "react";

import { Sparkline, type SparklineColor } from "./Sparkline";
import { deltaPercent, type KpiDelta } from "./ui-helpers";

interface KpiCardProps {
  label: string;
  value: ReactNode;
  icon?: ReactNode;
  delta?: KpiDelta;
  sparkline?: readonly number[];
  sparklineLabel?: string;
  sparklineColor?: SparklineColor;
  hint?: ReactNode;
  loading?: boolean;
}

function DeltaText({ delta }: { delta: KpiDelta }) {
  const pct = deltaPercent(delta);
  if (pct === null) {
    return null;
  }
  const up = pct >= 0;
  const good = up === (delta.goodWhen === "up");
  const Icon = up ? IconArrowUpRight : IconArrowDownRight;
  const rounded = Math.abs(pct) >= 10 ? Math.round(Math.abs(pct)) : Math.round(Math.abs(pct) * 10) / 10;
  return (
    <Group gap={2} wrap="nowrap" c={good ? "var(--dr-success)" : "var(--dr-danger)"} className="dr-num">
      <Icon size={14} stroke={2} aria-hidden />
      <Text component="span" size="sm" fw={600} c="inherit">
        {rounded}%
      </Text>
      <VisuallyHidden>{up ? "increase" : "decrease"} compared with the previous period</VisuallyHidden>
      <Text component="span" size="xs" c="dimmed" aria-hidden>
        vs prev.
      </Text>
    </Group>
  );
}

const SPARK_HEIGHT = 32;

/** KPI tile with optional trend line (UI_REDESIGN §6). Height is fixed so loading causes no layout shift. */
export function KpiCard({
  label,
  value,
  icon,
  delta,
  sparkline,
  sparklineLabel,
  sparklineColor = "flow",
  hint,
  loading = false,
}: KpiCardProps) {
  return (
    <Card padding="md" style={{ minHeight: 132 }}>
      <Stack gap={6} h="100%">
        <Group gap="xs" wrap="nowrap" c="dimmed">
          {icon}
          <Text size="sm" c="dimmed" fw={500}>
            {label}
          </Text>
        </Group>
        {loading ? (
          <Skeleton height={30} width="60%" radius="sm" />
        ) : (
          <Group gap="sm" align="baseline" wrap="wrap">
            <Text component="span" fz={26} fw={650} lh={1.15} className="dr-num">
              {value}
            </Text>
            {delta && <DeltaText delta={delta} />}
          </Group>
        )}
        {hint && (
          <Text size="xs" c="dimmed">
            {hint}
          </Text>
        )}
        {sparkline !== undefined &&
          (loading ? (
            <Skeleton height={SPARK_HEIGHT} radius="sm" />
          ) : (
            <div style={{ marginTop: "auto" }}>
              <Sparkline data={sparkline} ariaLabel={sparklineLabel ?? label} color={sparklineColor} height={SPARK_HEIGHT} />
            </div>
          ))}
      </Stack>
    </Card>
  );
}
