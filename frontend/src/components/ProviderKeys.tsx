import { Anchor, Group, Loader, Stack, Text } from "@mantine/core";
import { IconKey } from "@tabler/icons-react";
import { Link } from "react-router-dom";

import { useKeysQuery } from "../api/queries";
import { MonoText } from "./MonoText";
import { SectionCard } from "./SectionCard";
import { StatusBadge } from "./StatusBadge";

/** Compact list of the local keys bound to a provider, linking to each key. */
export function ProviderKeys({ providerId, keyCount }: { providerId: string; keyCount: number }) {
  const keysQuery = useKeysQuery({ provider_id: providerId });
  return (
    <SectionCard title="Keys on this provider" icon={<IconKey size={20} aria-hidden />}>
      {keysQuery.isPending ? (
        <Loader size="sm" />
      ) : keysQuery.isError || keysQuery.data.length === 0 ? (
        <Text size="sm" c="dimmed">
          {keyCount === 0 ? "No local keys use this provider yet." : "Could not load keys."}
        </Text>
      ) : (
        <Stack gap="xs" component="ul" p={0} m={0} style={{ listStyle: "none" }}>
          {keysQuery.data.map((key) => (
            <Group component="li" key={key.id} justify="space-between" wrap="nowrap">
              <Group gap="sm" wrap="nowrap" style={{ minWidth: 0 }}>
                <Anchor component={Link} to={`/keys/${key.id}`} truncate="end">
                  {key.name}
                </Anchor>
                <MonoText size="xs">{key.key_prefix}</MonoText>
              </Group>
              <StatusBadge status={key.status} />
            </Group>
          ))}
        </Stack>
      )}
    </SectionCard>
  );
}
