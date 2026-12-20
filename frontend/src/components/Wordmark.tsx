import { Group, Stack, Text } from "@mantine/core";

import { Logo } from "./Logo";

interface WordmarkProps {
  size?: "sm" | "lg";
  withTagline?: boolean;
}

export const TAGLINE = "Route your tokens. Survive the drought.";

export function Wordmark({ size = "sm", withTagline = false }: WordmarkProps) {
  const large = size === "lg";
  return (
    <Group gap={large ? "md" : "sm"} wrap="nowrap" align="center">
      <Logo size={large ? 56 : 36} alt="" />
      <Stack gap={2}>
        <Text component="span" className="dr-display" fw={700} fz={large ? 32 : 20} lh={1.1}>
          Droutey
        </Text>
        {withTagline && (
          <Text component="span" fz={large ? "md" : "xs"} c="dimmed" lh={1.3}>
            {TAGLINE}
          </Text>
        )}
      </Stack>
    </Group>
  );
}
