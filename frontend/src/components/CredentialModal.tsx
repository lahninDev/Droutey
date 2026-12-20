import { Alert, Button, Group, Modal, PasswordInput, Stack, Text } from "@mantine/core";
import { useForm } from "@mantine/form";
import { useState } from "react";

import { ApiError } from "../api/client";

interface CredentialModalProps {
  opened: boolean;
  onClose: () => void;
  onSubmit: (credential: string) => Promise<void>;
}

interface CredentialFormProps {
  onClose: () => void;
  onSubmit: (credential: string) => Promise<void>;
}

function CredentialForm({ onClose, onSubmit }: CredentialFormProps) {
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const form = useForm({
    initialValues: { credential: "" },
    validate: {
      credential: (value) => {
        if (value.length === 0) {
          return "Credential is required.";
        }
        if (value.length > 4096) {
          return "Credential must be at most 4096 characters.";
        }
        return null;
      },
    },
  });

  const handleSubmit = form.onSubmit(async (values) => {
    setErrorMessage(null);
    setSubmitting(true);
    try {
      await onSubmit(values.credential);
      form.reset();
      onClose();
    } catch (error) {
      setErrorMessage(error instanceof ApiError ? error.message : "Failed to replace credential.");
    } finally {
      setSubmitting(false);
    }
  });

  return (
    <form onSubmit={handleSubmit}>
      <Stack>
        <Text size="sm" c="dimmed">
          The upstream credential is write-only. Enter a new value to replace the stored one; the
          current value cannot be viewed.
        </Text>
        {errorMessage !== null && <Alert color="ember">{errorMessage}</Alert>}
        <PasswordInput
          label="New credential"
          autoComplete="new-password"
          autoFocus
          {...form.getInputProps("credential")}
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose} disabled={submitting}>
            Cancel
          </Button>
          <Button type="submit" loading={submitting}>
            Replace credential
          </Button>
        </Group>
      </Stack>
    </form>
  );
}

export function CredentialModal({ opened, onClose, onSubmit }: CredentialModalProps) {
  return (
    <Modal opened={opened} onClose={onClose} title="Replace credential" centered>
      {opened && <CredentialForm onClose={onClose} onSubmit={onSubmit} />}
    </Modal>
  );
}
