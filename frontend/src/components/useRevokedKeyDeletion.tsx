import { Text } from "@mantine/core";
import { modals } from "@mantine/modals";
import { notifications } from "@mantine/notifications";

import { ApiError } from "../api/client";
import { useDeleteKeyMutation, useMetaQuery, usePurgeRevokedKeysMutation } from "../api/queries";

function errorText(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/** "Revoked keys are also deleted automatically 30 days after revocation." (or nothing when retention is off). */
export function useAutoDeleteNote(): string {
  const days = useMetaQuery().data?.revoked_key_retention_days;
  if (days === undefined || days <= 0) {
    return "";
  }
  return `Revoked keys are also deleted automatically ${days} day${days === 1 ? "" : "s"} after revocation.`;
}

const HISTORY_NOTE = "Their request history stays in Activity, without a key name. This cannot be undone.";

/** Confirmed, permanent deletion of revoked keys (ADR-030): one at a time or all at once. */
export function useRevokedKeyDeletion(options: { onDeleted?: () => void } = {}) {
  const deleteKey = useDeleteKeyMutation();
  const purge = usePurgeRevokedKeysMutation();
  const autoNote = useAutoDeleteNote();

  const deleteOne = (key: { id: string; name: string }) => {
    modals.openConfirmModal({
      title: `Delete key ${key.name}?`,
      children: (
        <Text size="sm">
          The revoked key is removed permanently. {HISTORY_NOTE}
        </Text>
      ),
      labels: { confirm: "Delete key", cancel: "Cancel" },
      confirmProps: { color: "ember" },
      onConfirm: () =>
        deleteKey.mutate(key.id, {
          onSuccess: () => {
            notifications.show({ color: "leaf", title: "Key deleted", message: `${key.name} was deleted.` });
            options.onDeleted?.();
          },
          onError: (error) =>
            notifications.show({ color: "ember", title: "Could not delete key", message: errorText(error, "Failed to delete key.") }),
        }),
    });
  };

  const purgeAll = (count: number) => {
    modals.openConfirmModal({
      title: `Delete ${count} revoked key${count === 1 ? "" : "s"}?`,
      children: (
        <Text size="sm">
          All revoked keys are removed permanently. {HISTORY_NOTE} {autoNote}
        </Text>
      ),
      labels: { confirm: "Delete revoked keys", cancel: "Cancel" },
      confirmProps: { color: "ember" },
      onConfirm: () =>
        purge.mutate(undefined, {
          onSuccess: (data) =>
            notifications.show({
              color: "leaf",
              title: "Revoked keys deleted",
              message: `${data.deleted} revoked key${data.deleted === 1 ? " was" : "s were"} deleted.`,
            }),
          onError: (error) =>
            notifications.show({ color: "ember", title: "Could not delete keys", message: errorText(error, "Failed to delete keys.") }),
        }),
    });
  };

  return { deleteOne, purgeAll, pending: deleteKey.isPending || purge.isPending };
}
