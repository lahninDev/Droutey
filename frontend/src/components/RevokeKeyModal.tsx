import { Alert, Button, Group, Modal, Stack, TextInput } from "@mantine/core";
import { IconAlertTriangle } from "@tabler/icons-react";
import { useState } from "react";
import type { FormEvent } from "react";

export interface RevokeKeyModalProps {
  opened: boolean;
  keyName: string;
  onClose: () => void;
  onConfirm: () => void;
  loading?: boolean;
  errorMessage?: string | null;
}

export function RevokeKeyModal({
  opened,
  keyName,
  onClose,
  onConfirm,
  loading = false,
  errorMessage,
}: RevokeKeyModalProps) {
  const [confirmText, setConfirmText] = useState("");

  const matches = confirmText === keyName;

  const handleClose = () => {
    setConfirmText("");
    onClose();
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (matches && !loading) {
      setConfirmText("");
      onConfirm();
    }
  };

  return (
    <Modal opened={opened} onClose={handleClose} title="Revoke key" size="md">
      <form onSubmit={handleSubmit}>
        <Stack>
          <Alert color="ember" variant="light" icon={<IconAlertTriangle size={18} aria-hidden />}>
            Revoking <strong>{keyName}</strong> is permanent. In-flight requests using this key will
            be aborted, and the key can never be re-enabled or displayed again.
          </Alert>
          {errorMessage != null && <Alert color="ember">{errorMessage}</Alert>}
          <TextInput
            label={`Type "${keyName}" to confirm`}
            value={confirmText}
            onChange={(event) => setConfirmText(event.currentTarget.value)}
            autoComplete="off"
            disabled={loading}
            autoFocus
          />
          <Group justify="flex-end">
            <Button variant="default" onClick={handleClose}>
              Cancel
            </Button>
            <Button type="submit" color="ember" disabled={!matches} loading={loading}>
              Revoke key
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
