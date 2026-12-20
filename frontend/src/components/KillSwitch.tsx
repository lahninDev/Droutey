import { Box, Button } from "@mantine/core";
import { IconPlayerPause, IconPlayerPlay } from "@tabler/icons-react";

import { useKillSwitch } from "./useKillSwitch";

/**
 * Top-bar kill switch (UI_REDESIGN §7). Reachable from every page. Below the `sm` breakpoint only the icon is shown;
 * the accessible name stays the full label.
 */
export function KillSwitch() {
  const { enabled, isLoading, isUpdating, toggle } = useKillSwitch();
  const suspended = enabled === false;
  const label = suspended ? "Resume proxy" : "Suspend proxy";
  const Icon = suspended ? IconPlayerPlay : IconPlayerPause;
  return (
    <Button
      color={suspended ? "leaf" : "ember"}
      variant={suspended ? "filled" : "outline"}
      aria-label={label}
      title={label}
      px={12}
      onClick={toggle}
      loading={isLoading || isUpdating}
      disabled={enabled === undefined}
    >
      <Icon size={16} stroke={2} aria-hidden />
      <Box component="span" visibleFrom="sm" ml={8}>
        {label}
      </Box>
    </Button>
  );
}
