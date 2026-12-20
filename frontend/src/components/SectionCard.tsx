import { Card, Group, Title } from "@mantine/core";
import type { ReactNode } from "react";

interface SectionCardProps {
  title: ReactNode;
  /** A Tabler icon element, rendered decoratively before the title. */
  icon?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  /** Remove body padding, e.g. for edge-to-edge tables. */
  flush?: boolean;
}

export function SectionCard({ title, icon, actions, children, flush = false }: SectionCardProps) {
  return (
    <Card padding={0} className={flush ? "dr-section-flush" : undefined}>
      <Group justify="space-between" px="lg" pt="md" pb={flush ? "md" : 0} gap="sm" wrap="nowrap">
        <Group gap="xs" wrap="nowrap" c="var(--dr-text)">
          {icon}
          <Title order={2} size="h3">
            {title}
          </Title>
        </Group>
        {actions && <Group gap="xs">{actions}</Group>}
      </Group>
      <div style={flush ? undefined : { padding: "var(--mantine-spacing-md) var(--mantine-spacing-lg) var(--mantine-spacing-lg)" }}>
        {children}
      </div>
    </Card>
  );
}
