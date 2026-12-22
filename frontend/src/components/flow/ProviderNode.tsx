import { Badge, Group, Paper, Stack, Text, UnstyledButton } from "@mantine/core";
import { memo, type ReactNode } from "react";

import { LimitBar } from "../LimitBar";
import { MoneyText } from "../MoneyText";
import { StatusBadge } from "../StatusBadge";
import { KIND_LABELS } from "../ui-helpers";
import { providerNodeLabel, type FlowCluster } from "./flowLayout";

export interface ProviderSpend {
  today: string | null;
  month: string | null;
}

interface ProviderNodeProps {
  cluster: FlowCluster;
  spend: ProviderSpend;
  onOpen?: () => void;
  actions?: ReactNode;
  /** Extra controls under the stats, e.g. "Show keys" when collapsed. */
  footer?: ReactNode;
  nodeRef?: (element: HTMLDivElement | null) => void;
  /** Changes whenever something outside `cluster`/`spend` affects rendering (pending, collapsed). */
  version?: string;
}

/** An upstream provider in the Traffic Flow map (docs/TRAFFIC_FLOW.md §4). Never shows the credential. */
export function ProviderNode({ cluster, spend, onOpen, actions, footer, nodeRef }: ProviderNodeProps) {
  const { provider, keyCount, live } = cluster;
  const body = (
    <Stack gap={6} style={{ minWidth: 0 }}>
      <Text fw={650} truncate="end">
        {provider.name}
      </Text>
      <Group gap={6}>
        <Badge variant="outline" color="gray" size="sm" tt="none">
          {KIND_LABELS[provider.kind]}
        </Badge>
        <StatusBadge status={provider.enabled ? "enabled" : "disabled"} />
      </Group>
      <Text size="xs" c="dimmed">
        {keyCount} key{keyCount === 1 ? "" : "s"} ·{" "}
        <Text span size="xs" fw={live > 0 ? 600 : undefined} c={live > 0 ? "var(--dr-brand-text)" : "dimmed"}>
          {live} live
        </Text>
        {" · today "}
        <Text span size="xs" c="var(--dr-text)">
          <MoneyText amount={spend.today ?? "0"} digits={2} />
        </Text>
      </Text>
    </Stack>
  );
  return (
    <Paper
      ref={nodeRef}
      withBorder
      radius="md"
      p="md"
      data-enabled={provider.enabled ? "" : undefined}
      style={{
        position: "relative",
        zIndex: 1,
        borderColor: provider.enabled ? "var(--dr-flow)" : undefined,
        borderStyle: provider.enabled ? undefined : "dashed",
        background: provider.enabled ? undefined : "color-mix(in srgb, var(--dr-warning) 9%, var(--dr-surface))",
      }}
    >
      <Stack gap="sm">
        <Group justify="space-between" wrap="nowrap" align="flex-start" gap="xs">
          {onOpen ? (
            <UnstyledButton onClick={onOpen} aria-label={providerNodeLabel(cluster)} style={{ flex: 1, minWidth: 0 }}>
              {body}
            </UnstyledButton>
          ) : (
            <div role="group" aria-label={providerNodeLabel(cluster)} style={{ flex: 1, minWidth: 0 }}>
              {body}
            </div>
          )}
          {actions}
        </Group>
        {(provider.daily_cost_limit !== null || provider.monthly_cost_limit !== null) && (
          <Stack gap={6}>
            <LimitBar label="Daily cost" used={spend.today ?? "0"} limit={provider.daily_cost_limit} />
            <LimitBar label="Monthly cost" used={spend.month ?? "0"} limit={provider.monthly_cost_limit} />
          </Stack>
        )}
        {footer}
      </Stack>
    </Paper>
  );
}

/** ProviderNode that skips re-rendering when the poll changed nothing it shows (T-904). */
export const MemoProviderNode = memo(
  ProviderNode,
  (a, b) =>
    a.cluster.provider === b.cluster.provider &&
    a.cluster.live === b.cluster.live &&
    a.cluster.keyCount === b.cluster.keyCount &&
    a.cluster.hiddenCount === b.cluster.hiddenCount &&
    a.spend.today === b.spend.today &&
    a.spend.month === b.spend.month &&
    a.version === b.version &&
    (a.onOpen === undefined) === (b.onOpen === undefined),
);
