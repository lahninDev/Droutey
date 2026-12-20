import { Badge } from "@mantine/core";

import { STATUS_STYLES, type EntityStatus } from "./ui-helpers";

interface StatusBadgeProps {
  status: EntityStatus;
  size?: "xs" | "sm" | "md";
}

export function StatusBadge({ status, size = "sm" }: StatusBadgeProps) {
  const { color, label, Icon } = STATUS_STYLES[status];
  return (
    <Badge color={color} size={size} leftSection={<Icon size={13} stroke={2} aria-hidden />}>
      {label}
    </Badge>
  );
}
