import { Alert, Anchor, Badge, Button, Center, Group, Loader, Stack, Switch, Text } from "@mantine/core";
import { IconKey, IconPlugConnected, IconSettings } from "@tabler/icons-react";
import { notifications } from "@mantine/notifications";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiError } from "../api/client";
import {
  useProviderQuery,
  useReplaceCredentialMutation,
  useTestProviderMutation,
  useUpdateProviderMutation,
} from "../api/queries";
import { CredentialModal } from "../components/CredentialModal";
import { MonoText } from "../components/MonoText";
import { PageHeader } from "../components/PageHeader";
import { PriceTable } from "../components/PriceTable";
import { ProviderKeys } from "../components/ProviderKeys";
import { SectionCard } from "../components/SectionCard";
import { StatusBadge } from "../components/StatusBadge";
import { KIND_LABELS } from "../components/ui-helpers";
import { useProviderEnabled } from "../components/useProviderEnabled";
import { ProviderForm, type ProviderFormSubmitValues } from "../components/ProviderForm";

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

function ProviderDetail({ providerId }: { providerId: string }) {
  const providerQuery = useProviderQuery(providerId);
  const updateProvider = useUpdateProviderMutation();
  const providerEnabled = useProviderEnabled();
  const replaceCredential = useReplaceCredentialMutation();
  const testProvider = useTestProviderMutation();
  const [credentialOpened, setCredentialOpened] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  if (providerQuery.isPending) {
    return (
      <Center p="xl">
        <Loader />
      </Center>
    );
  }

  if (providerQuery.isError) {
    return (
      <Alert color="ember" title="Could not load provider">
        {errorMessage(providerQuery.error, "Failed to load provider.")}
      </Alert>
    );
  }

  const provider = providerQuery.data;

  const handleEnabledChange = (checked: boolean) => providerEnabled.setEnabled(providerId, checked);

  const handleUpdateSubmit = async (values: ProviderFormSubmitValues) => {
    setFormError(null);
    try {
      const result = await updateProvider.mutateAsync({
        providerId,
        body: {
          name: values.name,
          base_url: values.base_url,
          daily_cost_limit: values.daily_cost_limit,
          monthly_cost_limit: values.monthly_cost_limit,
        },
      });
      notifications.show({
        message:
          result.aborted_requests > 0
            ? `Provider updated. ${result.aborted_requests} in-flight request(s) aborted.`
            : "Provider updated.",
      });
    } catch (error) {
      setFormError(errorMessage(error, "Failed to update provider."));
    }
  };

  const handleReplaceCredential = async (credential: string) => {
    await replaceCredential.mutateAsync({ providerId, credential });
    notifications.show({ message: "Credential replaced." });
  };

  return (
    <Stack gap="lg">
      <PageHeader
        eyebrow={
          <Anchor component={Link} to="/providers" size="sm">
            ← Providers
          </Anchor>
        }
        title={provider.name}
        description={<MonoText>{provider.base_url}</MonoText>}
        actions={
          <>
            <Badge variant="outline" color="gray">
              {KIND_LABELS[provider.kind]}
            </Badge>
            <StatusBadge status={provider.enabled ? "enabled" : "disabled"} />
            <Switch
              checked={provider.enabled}
              onChange={(event) => handleEnabledChange(event.currentTarget.checked)}
              disabled={providerEnabled.pending}
              aria-label="Enabled"
            />
          </>
        }
      />
      <SectionCard title="Configuration and limits" icon={<IconSettings size={20} aria-hidden />}>
        <ProviderForm
          key={provider.id}
          mode="edit"
          initialValues={{
            name: provider.name,
            kind: provider.kind,
            base_url: provider.base_url,
            daily_cost_limit: provider.daily_cost_limit ?? "",
            monthly_cost_limit: provider.monthly_cost_limit ?? "",
          }}
          onSubmit={handleUpdateSubmit}
          submitting={updateProvider.isPending}
          submitLabel="Save changes"
          errorMessage={formError}
        />
      </SectionCard>
      <SectionCard
        title="Credential & connectivity"
        icon={<IconKey size={20} aria-hidden />}
        actions={
          <>
            <Button
              variant="default"
              leftSection={<IconPlugConnected size={16} aria-hidden />}
              onClick={() => testProvider.mutate(providerId)}
              loading={testProvider.isPending}
            >
              Test connectivity
            </Button>
            <Button variant="default" onClick={() => setCredentialOpened(true)}>
              Replace credential
            </Button>
          </>
        }
      >
        <Stack gap="sm">
          <Group gap="xs">
            <Text size="sm">Credential hint:</Text>
            <MonoText>{provider.credential_hint}</MonoText>
          </Group>
          <Text size="sm" c="dimmed">
            The upstream credential is write-only and cannot be viewed. Disabled providers reject new
            requests and abort in-flight requests.
          </Text>
          {testProvider.isError && (
            <Alert color="ember" title="Connectivity test failed">
              {errorMessage(testProvider.error, "Failed to run connectivity test.")}
            </Alert>
          )}
          {testProvider.isSuccess && (
            <Alert
              color={testProvider.data.ok ? "leaf" : "ember"}
              title={testProvider.data.ok ? "Connectivity OK" : "Connectivity failed"}
            >
              <Stack gap="xs">
                <Text size="sm">{testProvider.data.message}</Text>
                <Text size="xs" c="dimmed">
                  {[
                    testProvider.data.upstream_status !== null
                      ? `Upstream status ${testProvider.data.upstream_status}`
                      : null,
                    `${testProvider.data.latency_ms} ms`,
                    testProvider.data.model_count !== null
                      ? `${testProvider.data.model_count} models`
                      : null,
                  ]
                    .filter((part): part is string => part !== null)
                    .join(" · ")}
                </Text>
              </Stack>
            </Alert>
          )}
        </Stack>
      </SectionCard>
      <PriceTable
        providerId={provider.id}
        providerKind={provider.kind}
        providerBaseUrl={provider.base_url}
      />
      <ProviderKeys providerId={provider.id} keyCount={provider.key_count} />
      <CredentialModal
        opened={credentialOpened}
        onClose={() => setCredentialOpened(false)}
        onSubmit={handleReplaceCredential}
      />
    </Stack>
  );
}

export function ProviderDetailPage() {
  const { id } = useParams<{ id: string }>();
  if (id === undefined) {
    return <Alert color="ember">Provider not found.</Alert>;
  }
  return <ProviderDetail providerId={id} />;
}
