import { Button, Group, Paper, Stack, Text } from "@mantine/core";
import { IconPlayerPlay, IconPlayerPause } from "@tabler/icons-react";

import { useSettingsQuery } from "../../api/queries";
import { useKillSwitch } from "../useKillSwitch";

/**
 * Translucent layer over the map while the global kill switch is on (docs/TRAFFIC_FLOW.md §6).
 * Pointer events pass through to the node switches; only the card takes them.
 */
export function SuspendedOverlay() {
  const settings = useSettingsQuery();
  const { resume, isUpdating } = useKillSwitch();
  if (settings.data?.proxy_enabled !== false) {
    return null;
  }
  return (
    <div
      data-testid="flow-suspended-overlay"
      style={{
        position: "absolute",
        inset: 0,
        zIndex: 2,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        pointerEvents: "none",
        background: "color-mix(in srgb, var(--dr-surface) 62%, transparent)",
        borderRadius: "var(--mantine-radius-md)",
      }}
    >
      <Paper withBorder shadow="md" radius="md" p="md" role="status" style={{ pointerEvents: "auto", maxWidth: 360 }}>
        <Stack gap="sm" align="center">
          <Group gap={8} wrap="nowrap">
            <IconPlayerPause size={18} aria-hidden color="var(--dr-warning)" />
            <Text fw={600} size="sm">
              Proxy suspended — all traffic is blocked
            </Text>
          </Group>
          <Button
            size="compact-md"
            leftSection={<IconPlayerPlay size={14} aria-hidden />}
            loading={isUpdating}
            onClick={resume}
          >
            Resume proxy
          </Button>
        </Stack>
      </Paper>
    </div>
  );
}
