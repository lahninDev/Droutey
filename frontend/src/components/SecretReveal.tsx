import { Alert, Button, CopyButton, Group, Modal, Stack, Tabs, Text } from "@mantine/core";
import { IconAlertTriangle, IconCheck, IconCopy } from "@tabler/icons-react";

import type { components } from "../api/schema";

type ProviderKind = components["schemas"]["ProviderKind"];

export interface SecretRevealProps {
  opened: boolean;
  secret: string | null;
  keyName?: string;
  providerKind: ProviderKind | null;
  publicBaseUrl?: string | null;
  onClose: () => void;
}

function buildEnvSnippet(kind: ProviderKind, baseUrl: string, secret: string): string {
  if (kind === "openai") {
    return `export OPENAI_BASE_URL=${baseUrl}/v1\nexport OPENAI_API_KEY=${secret}`;
  }
  return `export ANTHROPIC_BASE_URL=${baseUrl}\nexport ANTHROPIC_API_KEY=${secret}`;
}

const TAB_LABELS: Record<ProviderKind, string> = { openai: "OpenAI-compatible", anthropic: "Anthropic-compatible" };

function CopyIconButton({ value, label, copiedLabel }: { value: string; label: string; copiedLabel: string }) {
  return (
    <CopyButton value={value} timeout={2000}>
      {({ copied, copy }) => (
        <Button
          size="xs"
          variant={copied ? "light" : "default"}
          color={copied ? "leaf" : undefined}
          onClick={copy}
          leftSection={copied ? <IconCheck size={14} aria-hidden /> : <IconCopy size={14} aria-hidden />}
        >
          {copied ? copiedLabel : label}
        </Button>
      )}
    </CopyButton>
  );
}

const codeStyle = {
  fontFamily: "var(--mantine-font-family-monospace)",
  fontSize: "var(--mantine-font-size-sm)",
  background: "var(--dr-surface-2)",
  border: "1px solid var(--dr-border)",
  borderRadius: "var(--mantine-radius-md)",
  padding: "var(--mantine-spacing-sm)",
  margin: 0,
  whiteSpace: "pre-wrap",
  overflowWrap: "anywhere",
} as const;

export function SecretReveal({ opened, secret, keyName, providerKind, publicBaseUrl, onClose }: SecretRevealProps) {
  if (secret === null) {
    return null;
  }

  const baseOrigin =
    publicBaseUrl !== null && publicBaseUrl !== undefined && publicBaseUrl !== ""
      ? publicBaseUrl
      : window.location.origin;
  const origin = baseOrigin.replace(/\/+$/, "");
  const kinds: ProviderKind[] = providerKind === null ? ["openai", "anthropic"] : [providerKind];

  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title={keyName === undefined ? "Key created" : `Key created: ${keyName}`}
      closeOnClickOutside={false}
      size="lg"
    >
      <Stack>
        <Alert color="ochre" variant="light" icon={<IconAlertTriangle size={18} aria-hidden />} title="Shown once. Copy it now.">
          This secret will not be shown again. Store it somewhere safe before closing this dialog.
        </Alert>
        <Stack gap={6}>
          <Text size="sm" fw={500}>
            Local key
          </Text>
          <Group gap="sm" align="flex-start" wrap="nowrap">
            <pre style={{ ...codeStyle, flex: 1, minWidth: 0 }} data-testid="secret-value">
              {secret}
            </pre>
            <CopyIconButton value={secret} label="Copy key" copiedLabel="Copied" />
          </Group>
        </Stack>
        <Stack gap={6}>
          <Text size="sm" fw={500}>
            Environment variables
          </Text>
          <Tabs defaultValue={kinds[0]} keepMounted={false}>
            {kinds.length > 1 && (
              <Tabs.List mb="xs">
                {kinds.map((kind) => (
                  <Tabs.Tab key={kind} value={kind}>
                    {TAB_LABELS[kind]}
                  </Tabs.Tab>
                ))}
              </Tabs.List>
            )}
            {kinds.map((kind) => (
              <Tabs.Panel key={kind} value={kind}>
                <pre style={codeStyle}>{buildEnvSnippet(kind, origin, secret)}</pre>
              </Tabs.Panel>
            ))}
          </Tabs>
        </Stack>
        <Group justify="flex-end">
          <Button onClick={onClose}>I&apos;ve copied it</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
