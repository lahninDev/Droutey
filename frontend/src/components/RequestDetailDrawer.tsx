import { Badge, Divider, Drawer, Group, Stack, Text } from "@mantine/core";
import type { ReactNode } from "react";

import { MoneyText } from "./MoneyText";
import { MonoText } from "./MonoText";
import { OutcomeBadge } from "./OutcomeBadge";
import type { components } from "../api/schema";
import { formatDurationMs, formatNumber, formatTimestamp } from "./request-format";

type RequestLogOut = components["schemas"]["RequestLogOut"];

interface RequestDetailDrawerProps {
  request: RequestLogOut | null;
  onClose: () => void;
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Group justify="space-between" align="flex-start" wrap="nowrap" gap="md">
      <Text size="sm" c="dimmed" w={130} style={{ flexShrink: 0 }}>
        {label}
      </Text>
      <div style={{ minWidth: 0, flex: 1, textAlign: "right", display: "flex", justifyContent: "flex-end" }}>
        {typeof children === "string" ? (
          <Text size="sm" className="dr-num" style={{ overflowWrap: "anywhere" }}>
            {children}
          </Text>
        ) : (
          children
        )}
      </div>
    </Group>
  );
}

function mono(value: string | null, size: "xs" | "sm" = "sm"): ReactNode {
  return value === null ? "—" : <MonoText size={size}>{value}</MonoText>;
}

/** Shows every RequestLogOut field and nothing else (T-607). Escape closes; focus returns to the opener. */
export function RequestDetailDrawer({ request, onClose }: RequestDetailDrawerProps) {
  return (
    <Drawer
      opened={request !== null}
      onClose={onClose}
      position="right"
      size="md"
      title="Request details"
      closeOnEscape
      returnFocus
      trapFocus
    >
      {request !== null && (
        <Stack gap="sm">
          <Group justify="space-between" wrap="nowrap">
            <OutcomeBadge outcome={request.outcome} />
            {request.stream && (
              <Badge size="sm" variant="light" color="oasis">
                stream
              </Badge>
            )}
          </Group>
          <Field label="Request ID">
            <MonoText copyable copyLabel="Copy request ID" size="xs">
              {request.id}
            </MonoText>
          </Field>
          <Field label="Started">{formatTimestamp(request.started_at)}</Field>
          <Divider />
          <Field label="Key">{request.key_name ?? "—"}</Field>
          <Field label="Key ID">{mono(request.key_id, "xs")}</Field>
          <Field label="Provider">{request.provider_name ?? "—"}</Field>
          <Field label="Provider ID">{mono(request.provider_id, "xs")}</Field>
          <Field label="Model">{mono(request.model)}</Field>
          <Field label="Endpoint">{mono(request.endpoint)}</Field>
          <Field label="Client IP">{mono(request.client_ip)}</Field>
          <Divider />
          <Field label="Error code">{request.error_code ?? "—"}</Field>
          <Field label="HTTP status">{request.http_status === null ? "—" : String(request.http_status)}</Field>
          <Field label="Upstream status">
            {request.upstream_status === null ? "—" : String(request.upstream_status)}
          </Field>
          <Field label="Duration">{formatDurationMs(request.duration_ms)}</Field>
          <Field label="Time to first byte">{formatDurationMs(request.ttfb_ms)}</Field>
          <Divider />
          <Field label="Input tokens">{formatNumber(request.input_tokens)}</Field>
          <Field label="Output tokens">{formatNumber(request.output_tokens)}</Field>
          <Field label="Cache read tokens">{formatNumber(request.cache_read_tokens)}</Field>
          <Field label="Cache write tokens">{formatNumber(request.cache_write_tokens)}</Field>
          <Field label="Usage complete">{request.usage_complete ? "Yes" : "No"}</Field>
          <Field label="Estimated cost">
            <MoneyText amount={request.estimated_cost} />
          </Field>
        </Stack>
      )}
    </Drawer>
  );
}
