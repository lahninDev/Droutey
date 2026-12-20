import { Group, Stack, Text, Title } from "@mantine/core";
import type { ReactNode } from "react";

interface PageHeaderProps {
  title: ReactNode;
  description?: ReactNode;
  /** Buttons on the right; wraps below the title on narrow screens. */
  actions?: ReactNode;
  /** Small line above the title (e.g. breadcrumbs or a status badge row). */
  eyebrow?: ReactNode;
}

/** The single h1 of every page (UI_REDESIGN §6). */
export function PageHeader({ title, description, actions, eyebrow }: PageHeaderProps) {
  return (
    <Group justify="space-between" align="flex-end" gap="md" mb="lg" wrap="wrap">
      <Stack gap={6} style={{ minWidth: 0 }}>
        {eyebrow}
        <Title order={1} className="dr-display">
          {title}
        </Title>
        {description && (
          <Text c="dimmed" size="md">
            {description}
          </Text>
        )}
      </Stack>
      {actions && (
        <Group gap="sm" wrap="wrap">
          {actions}
        </Group>
      )}
    </Group>
  );
}
