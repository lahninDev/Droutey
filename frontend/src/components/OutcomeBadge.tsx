import { Badge } from "@mantine/core";
import {
  IconAlertTriangle,
  IconCheck,
  IconClockExclamation,
  IconHandStop,
  IconPlugConnectedX,
  IconShieldX,
} from "@tabler/icons-react";
import type { ComponentType } from "react";

type IconType = ComponentType<{ size?: number; stroke?: number; "aria-hidden"?: boolean }>;

// UI_REDESIGN §5: success = leaf, policy rejection / interruptions = ochre, failures = ember.
const OUTCOME_STYLES: Record<string, { color: string; label: string; Icon: IconType }> = {
  success: { color: "leaf", label: "Success", Icon: IconCheck },
  rejected: { color: "ochre", label: "Rejected", Icon: IconShieldX },
  upstream_error: { color: "ember", label: "Upstream error", Icon: IconAlertTriangle },
  upstream_unreachable: { color: "ember", label: "Upstream unreachable", Icon: IconAlertTriangle },
  internal_error: { color: "ember", label: "Internal error", Icon: IconAlertTriangle },
  upstream_timeout: { color: "ochre", label: "Upstream timeout", Icon: IconClockExclamation },
  deadline_exceeded: { color: "ochre", label: "Deadline exceeded", Icon: IconClockExclamation },
  stream_interrupted: { color: "ochre", label: "Stream interrupted", Icon: IconPlugConnectedX },
  client_disconnected: { color: "ochre", label: "Client disconnected", Icon: IconPlugConnectedX },
  aborted: { color: "ochre", label: "Aborted", Icon: IconHandStop },
};

interface OutcomeBadgeProps {
  outcome: string;
}

export function OutcomeBadge({ outcome }: OutcomeBadgeProps) {
  const style = OUTCOME_STYLES[outcome];
  const label = style?.label ?? outcome.replaceAll("_", " ");
  const Icon = style?.Icon ?? IconAlertTriangle;
  return (
    <Badge
      color={style?.color ?? "gray"}
      size="sm"
      leftSection={<Icon size={12} stroke={2} aria-hidden />}
    >
      {label}
    </Badge>
  );
}
