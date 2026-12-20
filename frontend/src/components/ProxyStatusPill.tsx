import { Badge, Box } from "@mantine/core";
import { IconCircleCheck, IconHelpCircle, IconPlayerPause } from "@tabler/icons-react";

import { useSettingsQuery } from "../api/queries";

/** "Proxy active" / "Proxy suspended" pill in the top bar (UI_REDESIGN §5, §7). */
export function ProxyStatusPill() {
  const settingsQuery = useSettingsQuery();
  const enabled = settingsQuery.data?.proxy_enabled;
  if (enabled === undefined) {
    return (
      <Badge color="gray" size="lg" radius="xl" leftSection={<IconHelpCircle size={14} aria-hidden />}>
        {settingsQuery.isError ? "Status unknown" : "Checking…"}
      </Badge>
    );
  }
  return (
    <Badge
      color={enabled ? "leaf" : "ochre"}
      variant={enabled ? "light" : "filled"}
      size="lg"
      radius="xl"
      tt="none"
      role="status"
      leftSection={enabled ? <IconCircleCheck size={14} stroke={2} aria-hidden /> : <IconPlayerPause size={14} stroke={2} aria-hidden />}
    >
      <Box component="span" visibleFrom="sm">
        {enabled ? "Proxy active" : "Proxy suspended"}
      </Box>
      <Box component="span" hiddenFrom="sm">
        {enabled ? "Active" : "Suspended"}
      </Box>
    </Badge>
  );
}
