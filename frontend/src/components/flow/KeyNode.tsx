import { Group, Paper, Stack, Text, UnstyledButton } from "@mantine/core";
import type { ReactNode } from "react";

import { formatRelativeTime } from "../keys/keyHelpers";
import { LiveDot } from "../LiveDot";
import { STATUS_STYLES } from "../ui-helpers";
import { keyNodeLabel, type FlowKey } from "./flowLayout";

interface KeyNodeProps {
  item: FlowKey;
  /** Opens the detail drawer (T-704). Without it the node is not interactive. */
  onOpen?: () => void;
  /** Right-hand slot, e.g. the enable switch (T-704). */
  actions?: ReactNode;
  nodeRef?: (element: HTMLDivElement | null) => void;
}

const DOT_COLOR: Record<string, string> = {
  active: "var(--dr-success)",
  enabled: "var(--dr-success)",
  disabled: "var(--dr-warning)",
  expired: "var(--dr-warning)",
  revoked: "var(--dr-text-muted)",
};

function StatusLine({ item }: { item: FlowKey }) {
  if (item.status !== "active") {
    return (
      <Text size="xs" c={`var(--dr-${item.status === "revoked" ? "text-muted" : "warning"})`}>
        {STATUS_STYLES[item.status].label}
      </Text>
    );
  }
  const used = item.key.last_used_at === null ? "never used" : `last used ${formatRelativeTime(item.key.last_used_at)}`;
  return (
    <Text size="xs" c="dimmed">
      {item.live > 0 && (
        <Text span size="xs" fw={600} c="var(--dr-brand-text)">
          {item.live} live ·{" "}
        </Text>
      )}
      {used}
    </Text>
  );
}

/** A local key in the Traffic Flow map (docs/TRAFFIC_FLOW.md §4). */
export function KeyNode({ item, onOpen, actions, nodeRef }: KeyNodeProps) {
  const muted = item.status === "revoked";
  const tinted = item.status === "disabled" || item.status === "expired";
  const body = (
    <Stack gap={2} style={{ minWidth: 0 }}>
      <Group gap={8} wrap="nowrap">
        {item.live > 0 ? (
          <LiveDot />
        ) : (
          <span
            aria-hidden="true"
            style={{ width: 8, height: 8, borderRadius: "50%", flex: "none", background: DOT_COLOR[item.status] }}
          />
        )}
        <Text size="sm" fw={600} truncate="end" c={muted ? "dimmed" : undefined}>
          {item.key.name}
        </Text>
      </Group>
      <Text size="xs" ff="monospace" c="dimmed" truncate="end">
        {item.key.key_prefix}
      </Text>
      <StatusLine item={item} />
    </Stack>
  );
  return (
    <Paper
      ref={nodeRef}
      withBorder
      radius="md"
      px="sm"
      py={10}
      data-status={item.status}
      data-live={item.live > 0 ? "" : undefined}
      style={{
        position: "relative",
        zIndex: 1,
        borderStyle: tinted || muted ? "dashed" : undefined,
        background: tinted ? "color-mix(in srgb, var(--dr-warning) 9%, var(--dr-surface))" : undefined,
        borderColor: item.live > 0 ? "var(--dr-flow)" : undefined,
        opacity: muted ? 0.75 : undefined,
      }}
    >
      <Group justify="space-between" wrap="nowrap" gap="xs">
        {onOpen ? (
          <UnstyledButton onClick={onOpen} aria-label={keyNodeLabel(item)} style={{ flex: 1, minWidth: 0 }}>
            {body}
          </UnstyledButton>
        ) : (
          <div aria-label={keyNodeLabel(item)} role="group" style={{ flex: 1, minWidth: 0 }}>
            {body}
          </div>
        )}
        {actions}
      </Group>
    </Paper>
  );
}
