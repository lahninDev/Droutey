import { ActionIcon, CopyButton, Group, Text, Tooltip } from "@mantine/core";
import { IconCheck, IconCopy } from "@tabler/icons-react";

interface MonoTextProps {
  children: string;
  copyable?: boolean;
  /** Truncate with ellipsis at this width; the full value stays in the tooltip/title. */
  maxWidth?: number | string;
  size?: "xs" | "sm" | "md";
  /** Accessible name for the copy button, e.g. "Copy request ID". */
  copyLabel?: string;
}

/** Monospace identifiers: key prefixes, model IDs, URLs, request IDs (UI_REDESIGN §4.2). */
export function MonoText({ children, copyable = false, maxWidth, size = "sm", copyLabel = "Copy" }: MonoTextProps) {
  return (
    <Group gap={4} wrap="nowrap" style={{ minWidth: 0 }}>
      <Text ff="monospace" size={size} truncate={maxWidth !== undefined ? "end" : undefined} maw={maxWidth} title={children}>
        {children}
      </Text>
      {copyable && (
        <CopyButton value={children} timeout={1500}>
          {({ copied, copy }) => (
            <Tooltip label={copied ? "Copied" : copyLabel}>
              <ActionIcon variant="subtle" color={copied ? "leaf" : "gray"} size="sm" onClick={copy} aria-label={copyLabel}>
                {copied ? <IconCheck size={14} aria-hidden /> : <IconCopy size={14} aria-hidden />}
              </ActionIcon>
            </Tooltip>
          )}
        </CopyButton>
      )}
    </Group>
  );
}
