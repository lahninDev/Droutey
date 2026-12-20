import { Alert, Button, Center, Group, Loader, PasswordInput, SimpleGrid, Stack, Table, Text } from "@mantine/core";
import { useForm } from "@mantine/form";
import { notifications } from "@mantine/notifications";
import { useState, type ReactNode } from "react";

import { ApiError } from "../api/client";
import {
  useChangePasswordMutation,
  useMetaQuery,
  useTemplatesQuery,
} from "../api/queries";
import { IconDatabase, IconKey, IconTemplate } from "@tabler/icons-react";
import { MonoText } from "../components/MonoText";
import { PageHeader } from "../components/PageHeader";
import { RefreshTemplatesButton } from "../components/RefreshTemplatesButton";
import { SectionCard } from "../components/SectionCard";

function describeError(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message !== "") {
    return error.message;
  }
  return fallback;
}

function ChangePasswordPanel() {
  const changePassword = useChangePasswordMutation();
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const form = useForm({
    initialValues: { currentPassword: "", newPassword: "", confirmPassword: "" },
    validate: {
      currentPassword: (value) => (value.length === 0 ? "Current password is required." : null),
      newPassword: (value) => {
        if (value.length < 12) {
          return "New password must be at least 12 characters.";
        }
        if (value.length > 256) {
          return "New password must be at most 256 characters.";
        }
        return null;
      },
      confirmPassword: (value, values) =>
        value !== values.newPassword ? "Passwords do not match." : null,
    },
  });

  const handleSubmit = form.onSubmit((values) => {
    setErrorMessage(null);
    changePassword.mutate(
      {
        current_password: values.currentPassword,
        new_password: values.newPassword,
      },
      {
        onSuccess: () => {
          form.reset();
          notifications.show({
            color: "leaf",
            title: "Password changed",
            message: "All other sessions have been signed out.",
          });
        },
        onError: (error) => {
          setErrorMessage(
            error instanceof ApiError ? error.message : "Could not change the password.",
          );
        },
      },
    );
  });

  return (
    <SectionCard title="Password" icon={<IconKey size={20} aria-hidden />}>
      <Stack>
        <Text size="sm" c="dimmed">
          Changing the password signs out all other sessions.
        </Text>
        <form onSubmit={handleSubmit}>
          <Stack>
            {errorMessage !== null && <Alert color="ember">{errorMessage}</Alert>}
            <PasswordInput
              label="Current password"
              autoComplete="current-password"
              {...form.getInputProps("currentPassword")}
            />
            <PasswordInput
              label="New password"
              description="12 to 256 characters."
              autoComplete="new-password"
              {...form.getInputProps("newPassword")}
            />
            <PasswordInput
              label="Confirm new password"
              autoComplete="new-password"
              {...form.getInputProps("confirmPassword")}
            />
            <Group>
              <Button type="submit" loading={changePassword.isPending}>
                Change password
              </Button>
            </Group>
          </Stack>
        </form>
      </Stack>
    </SectionCard>
  );
}

function InfoRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Table.Tr>
      <Table.Th w={190} fw={500} c="dimmed">
        {label}
      </Table.Th>
      <Table.Td>{children}</Table.Td>
    </Table.Tr>
  );
}

function MetaPanel() {
  const metaQuery = useMetaQuery();

  return (
    <SectionCard title="Instance" icon={<IconDatabase size={20} aria-hidden />}>
      {metaQuery.isPending ? (
        <Center py="sm">
          <Loader size="sm" />
        </Center>
      ) : metaQuery.isError ? (
        <Alert color="ember" title="Could not load instance information">
          <Stack gap="xs" align="flex-start">
            <Text size="sm">{describeError(metaQuery.error, "Request failed.")}</Text>
            <Button size="xs" variant="light" onClick={() => void metaQuery.refetch()}>
              Retry
            </Button>
          </Stack>
        </Alert>
      ) : (
        <Table>
          <Table.Tbody>
            <InfoRow label="Version">
              <MonoText>{metaQuery.data.version}</MonoText>
            </InfoRow>
            <InfoRow label="Public base URL">
              {metaQuery.data.public_base_url === null ? (
                <Text size="sm">Not configured</Text>
              ) : (
                <MonoText copyable copyLabel="Copy public base URL">
                  {metaQuery.data.public_base_url}
                </MonoText>
              )}
            </InfoRow>
            <InfoRow label="Dropped usage records">
              <Text size="sm" className="dr-num">
                {metaQuery.data.dropped_usage_records}
              </Text>
            </InfoRow>
            <InfoRow label="Log retention">
              <Text size="sm" className="dr-num">
                {metaQuery.data.log_retention_days} days
              </Text>
            </InfoRow>
          </Table.Tbody>
        </Table>
      )}
    </SectionCard>
  );
}

function TemplatesPanel() {
  const templatesQuery = useTemplatesQuery();
  return (
    <SectionCard
      title="Model templates"
      icon={<IconTemplate size={20} aria-hidden />}
      actions={<RefreshTemplatesButton />}
    >
      {templatesQuery.isPending ? (
        <Center py="sm">
          <Loader size="sm" />
        </Center>
      ) : templatesQuery.isError ? (
        <Alert color="ember" title="Could not load templates">
          {describeError(templatesQuery.error, "Request failed.")}
        </Alert>
      ) : (
        <Stack gap="sm">
          <Table>
            <Table.Tbody>
              <InfoRow label="Source">
                <MonoText>{templatesQuery.data.source}</MonoText>
              </InfoRow>
              <InfoRow label="Snapshot date">
                <Text size="sm" className="dr-num">
                  {templatesQuery.data.snapshot_date}
                </Text>
              </InfoRow>
              <InfoRow label="Providers">
                <Text size="sm" className="dr-num">
                  {templatesQuery.data.providers.length}
                </Text>
              </InfoRow>
            </Table.Tbody>
          </Table>
          <Text size="xs" c="dimmed">
            {templatesQuery.data.stale_notice}
          </Text>
        </Stack>
      )}
    </SectionCard>
  );
}

export function SettingsPage() {
  return (
    <Stack>
      <PageHeader title="Settings" description="Admin password, instance information and model templates." />
      <SimpleGrid cols={{ base: 1, md: 2 }} spacing="lg" style={{ alignItems: "start" }}>
        <ChangePasswordPanel />
        <Stack gap="lg">
          <MetaPanel />
          <TemplatesPanel />
        </Stack>
      </SimpleGrid>
    </Stack>
  );
}
