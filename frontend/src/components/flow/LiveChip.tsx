import { Badge, Group, Stack, Text, Tooltip } from "@mantine/core";

import type { ActiveRequest } from "./FlowEdges";

const MAX_ROWS = 5;

function formatAge(ageMs: number): string {
  return `${(Math.max(0, ageMs) / 1000).toFixed(1)} s`;
}

interface LiveChipProps {
  requests: readonly ActiveRequest[];
  /** Number of in-flight requests (may exceed requests.length only if the caller says so). */
  count: number;
  /** Centre of the chip in cluster coordinates. */
  x: number;
  y: number;
}

/** Compact "N live" chip at the midpoint of a live edge; hover/focus lists the in-flight requests. */
export function LiveChip({ requests, count, x, y }: LiveChipProps) {
  const shown = requests.slice(0, MAX_ROWS);
  const more = Math.max(count, requests.length) - shown.length;
  const label = (
    <Stack gap={2}>
      {shown.map((request) => (
        <Group
          key={request.request_id}
          gap="xs"
          wrap="nowrap"
          justify="space-between"
        >
          <Text span ff="monospace" fz="xs">
            {request.model ?? "unknown model"}
          </Text>
          <Text span fz="xs">
            {request.stream ? "stream" : "request"} ·{" "}
            {formatAge(request.age_ms)}
          </Text>
        </Group>
      ))}
      {more > 0 && (
        <Text span fz="xs">
          +{more} more
        </Text>
      )}
    </Stack>
  );
  return (
    <div
      style={{
        position: "absolute",
        left: x,
        top: y,
        transform: "translate(-50%, -50%)",
        zIndex: 2,
      }}
    >
      <Tooltip
        label={label}
        events={{ hover: true, focus: true, touch: true }}
        withArrow
        multiline
      >
        <Badge
          tabIndex={0}
          aria-label={`${count} ${count === 1 ? "request" : "requests"} in flight`}
          variant="light"
          color="oasis"
          size="md"
          tt="none"
          fw={600}
          style={{
            cursor: "default",
            backgroundColor: "var(--mantine-color-body)",
            backgroundImage:
              "linear-gradient(var(--dr-flow-soft), var(--dr-flow-soft))",
            overflow: "visible",
            lineHeight: 1.4,
            height: "auto",
            paddingBlock: 2,
            color: "var(--dr-flow)",
            border: "1px solid var(--dr-flow)",
          }}
        >
          {count} live
        </Badge>
      </Tooltip>
    </div>
  );
}
