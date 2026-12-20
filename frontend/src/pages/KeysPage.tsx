import { ActionIcon, Alert, Anchor, Badge, Button, Group, Modal, Select, Skeleton, Stack, Table, Text, Tooltip, VisuallyHidden } from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import { IconKey, IconPlus, IconTrash } from "@tabler/icons-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { ApiError } from "../api/client";
import {
  useActiveRequestsQuery,
  useCreateKeyMutation,
  useKeysQuery,
  useMetaQuery,
  useProvidersQuery,
} from "../api/queries";
import type { components } from "../api/schema";
import { EmptyState } from "../components/EmptyState";
import { KeyForm } from "../components/KeyForm";
import { collapseModels, effectiveKeyStatus, formatAbsolute, formatRelativeTime, limitParts } from "../components/keys/keyHelpers";
import { LiveDot } from "../components/LiveDot";
import { MonoText } from "../components/MonoText";
import { PageHeader } from "../components/PageHeader";
import { SecretReveal } from "../components/SecretReveal";
import { SectionCard } from "../components/SectionCard";
import { StatusBadge } from "../components/StatusBadge";
import { useAutoDeleteNote, useRevokedKeyDeletion } from "../components/useRevokedKeyDeletion";

type KeyStatus = components["schemas"]["KeyStatus"];
type KeyOut = components["schemas"]["KeyOut"];

function errorText(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

function ModelChips({ models }: { models: string[] }) {
  if (models.length === 0) {
    return (
      <Text size="sm" c="dimmed">
        All models
      </Text>
    );
  }
  const { shown, hidden } = collapseModels(models, 2);
  return (
    <Group gap={4} wrap="nowrap">
      {shown.map((model) => (
        <Badge key={model} variant="light" color="gray" tt="none" ff="monospace" fw={500} title={model}>
          {model}
        </Badge>
      ))}
      {hidden > 0 && (
        <Badge variant="outline" color="gray" tt="none" title={models.slice(2).join(", ")}>
          +{hidden}
        </Badge>
      )}
    </Group>
  );
}

function LiveCount({ count }: { count: number }) {
  if (count === 0) {
    return (
      <Text size="sm" c="dimmed" className="dr-num">
        0
      </Text>
    );
  }
  return (
    <Group gap={6} wrap="nowrap" aria-label={`${count} in-flight`}>
      <LiveDot />
      <Text size="sm" fw={600} className="dr-num">
        {count}
      </Text>
    </Group>
  );
}

export function KeysPage() {
  const [providerId, setProviderId] = useState<string | null>(null);
  const [status, setStatus] = useState<KeyStatus | null>(null);
  const [createOpened, { open: openCreate, close: closeCreate }] = useDisclosure(false);
  const [searchParams, setSearchParams] = useSearchParams();
  // Deep link /keys?new=1&provider_id=… (Traffic Flow "Create key") opens the create modal with that provider selected.
  const deepLinkOpen = searchParams.get("new") === "1";
  const defaultProviderId = deepLinkOpen ? searchParams.get("provider_id") : null;
  const clearDeepLink = () => {
    if (deepLinkOpen) {
      setSearchParams({}, { replace: true });
    }
  };
  const [createError, setCreateError] = useState<string | null>(null);
  const [reveal, setReveal] = useState<{ key: KeyOut; secret: string } | null>(null);

  const providersQuery = useProvidersQuery();
  const metaQuery = useMetaQuery();
  const activeQuery = useActiveRequestsQuery();
  const keysQuery = useKeysQuery({
    provider_id: providerId ?? undefined,
    status: status ?? undefined,
    include_revoked: status === "revoked",
  });
  const createKey = useCreateKeyMutation();

  const openCreateModal = () => {
    setCreateError(null);
    openCreate();
  };

  const closeCreateModal = () => {
    clearDeepLink();
    setCreateError(null);
    closeCreate();
  };

  const handleCreate = (body: components["schemas"]["KeyCreate"]) => {
    setCreateError(null);
    createKey.mutate(
      {
        body,
        onCreated: (created) => {
          setReveal(created);
          closeCreateModal();
        },
      },
      {
        onError: (error) => {
          setCreateError(errorText(error, "Failed to create key."));
        },
      },
    );
  };

  const revealProviderKind =
    reveal === null
      ? null
      : (providersQuery.data?.find((provider) => provider.id === reveal.key.provider_id)?.kind ?? null);

  const providers = providersQuery.data ?? [];
  const keys = keysQuery.data ?? [];
  const liveByKey = new Map<string, number>();
  for (const request of activeQuery.data ?? []) {
    liveByKey.set(request.key_id, (liveByKey.get(request.key_id) ?? 0) + 1);
  }

  // Revoked keys are hidden by default; count them separately so "Delete revoked keys" is always available.
  const revokedQuery = useKeysQuery({ status: "revoked", include_revoked: true });
  const revokedCount = revokedQuery.data?.length ?? 0;
  const deletion = useRevokedKeyDeletion();
  const autoDeleteNote = useAutoDeleteNote();

  const createButton = (
    <Button onClick={openCreateModal} leftSection={<IconPlus size={16} aria-hidden />}>
      Create key
    </Button>
  );

  return (
    <Stack gap="md">
      <PageHeader
        title="Keys"
        description="Local keys your agents use instead of the real upstream credential."
        actions={
          <>
            {revokedCount > 0 && (
              <Button
                variant="outline"
                color="ember"
                leftSection={<IconTrash size={16} aria-hidden />}
                onClick={() => deletion.purgeAll(revokedCount)}
                loading={deletion.pending}
              >
                Delete revoked keys ({revokedCount})
              </Button>
            )}
            {createButton}
          </>
        }
      />
      {status === "revoked" && autoDeleteNote !== "" && (
        <Text size="xs" c="dimmed">
          {autoDeleteNote}
        </Text>
      )}

      <Group align="flex-end" gap="md">
        <Select
          label="Provider"
          placeholder="All providers"
          clearable
          w={{ base: "100%", xs: 240 }}
          data={providers.map((provider) => ({
            value: provider.id,
            label: `${provider.name} (${provider.kind})`,
          }))}
          value={providerId}
          onChange={(value) => setProviderId(value)}
          disabled={providersQuery.isPending}
        />
        <Select
          label="Status"
          placeholder="All non-revoked"
          clearable
          w={{ base: "100%", xs: 220 }}
          data={[
            { value: "active", label: "Active" },
            { value: "disabled", label: "Disabled" },
            { value: "revoked", label: "Revoked" },
          ]}
          value={status}
          onChange={(value) => setStatus(value as KeyStatus | null)}
        />
      </Group>

      <SectionCard title="All keys" icon={<IconKey size={20} aria-hidden />} flush>
        {keysQuery.isPending ? (
          <Stack gap="xs" px="lg" pb="lg">
            <Skeleton height={32} />
            <Skeleton height={32} />
            <Skeleton height={32} />
          </Stack>
        ) : keysQuery.isError ? (
          <Alert color="ember" title="Could not load keys" m="lg" mt={0}>
            {errorText(keysQuery.error, "Failed to load keys.")}
          </Alert>
        ) : keys.length === 0 ? (
          <EmptyState
            icon={<IconKey size={22} aria-hidden />}
            title="No keys found"
            description="Create a local key to give an agent access through Droutey."
            action={createButton}
          />
        ) : (
          <Table.ScrollContainer minWidth={980}>
            <Table highlightOnHover verticalSpacing="sm" horizontalSpacing="md" fz="sm">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Name</Table.Th>
                  <Table.Th>Provider</Table.Th>
                  <Table.Th>Prefix</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th>Models</Table.Th>
                  <Table.Th>Limits</Table.Th>
                  <Table.Th>Last used</Table.Th>
                  <Table.Th ta="right">In flight</Table.Th>
                  <Table.Th w={48}>
                    <VisuallyHidden>Actions</VisuallyHidden>
                  </Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {keys.map((key) => {
                  const muted = key.status === "revoked";
                  const limits = limitParts(key);
                  return (
                    <Table.Tr key={key.id} style={muted ? { opacity: 0.6 } : undefined}>
                      <Table.Td>
                        <Anchor component={Link} to={`/keys/${key.id}`} fw={600} c="inherit">
                          {key.name}
                        </Anchor>
                      </Table.Td>
                      <Table.Td>{key.provider_name}</Table.Td>
                      <Table.Td>
                        <MonoText>{key.key_prefix}</MonoText>
                      </Table.Td>
                      <Table.Td>
                        <StatusBadge status={effectiveKeyStatus(key)} />
                      </Table.Td>
                      <Table.Td>
                        <ModelChips models={key.allowed_models} />
                      </Table.Td>
                      <Table.Td>
                        {limits.length === 0 ? (
                          <Text size="sm" c="dimmed">
                            No limits
                          </Text>
                        ) : (
                          <Text size="sm" className="dr-num">
                            {limits.join(" · ")}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm" title={formatAbsolute(key.last_used_at)} style={{ whiteSpace: "nowrap" }}>
                          {formatRelativeTime(key.last_used_at)}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <Group justify="flex-end">
                          <LiveCount count={liveByKey.get(key.id) ?? 0} />
                        </Group>
                      </Table.Td>
                      <Table.Td>
                        {muted && (
                          <Tooltip label="Delete key">
                            <ActionIcon
                              variant="subtle"
                              color="ember"
                              aria-label={`Delete key ${key.name}`}
                              onClick={() => deletion.deleteOne(key)}
                            >
                              <IconTrash size={16} aria-hidden />
                            </ActionIcon>
                          </Tooltip>
                        )}
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </SectionCard>

      <Modal opened={createOpened || deepLinkOpen} onClose={closeCreateModal} title="Create key" size="lg">
        {(createOpened || deepLinkOpen) &&
          (providersQuery.isPending ? (
            <Skeleton height={120} />
          ) : providersQuery.isError ? (
            <Alert color="ember">{errorText(providersQuery.error, "Failed to load providers.")}</Alert>
          ) : providers.length === 0 ? (
            <Alert color="ochre">Create a provider before creating a key.</Alert>
          ) : (
            <KeyForm
              mode="create"
              providers={providers}
              defaultProviderId={defaultProviderId}
              submitting={createKey.isPending}
              errorMessage={createError}
              onSubmit={handleCreate}
              onCancel={closeCreateModal}
            />
          ))}
      </Modal>

      {reveal !== null && (
        <SecretReveal
          opened
          secret={reveal.secret}
          keyName={reveal.key.name}
          providerKind={revealProviderKind}
          publicBaseUrl={metaQuery.data?.public_base_url ?? null}
          onClose={() => setReveal(null)}
        />
      )}
    </Stack>
  );
}
