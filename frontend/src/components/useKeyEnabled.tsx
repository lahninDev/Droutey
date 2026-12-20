import { Text } from "@mantine/core";
import { modals } from "@mantine/modals";
import { notifications } from "@mantine/notifications";

import { ApiError } from "../api/client";
import { useUpdateKeyMutation } from "../api/queries";

/** Enable/disable a key; disabling asks for confirmation first (it aborts in-flight requests). */
export function useKeyEnabled() {
  const updateKey = useUpdateKeyMutation();

  const apply = (id: string, nextStatus: "active" | "disabled") => {
    updateKey.mutate(
      { id, body: { status: nextStatus } },
      {
        onSuccess: (data) => {
          const baseMessage = nextStatus === "active" ? "The key is active again." : "New requests will be rejected.";
          notifications.show({
            color: "leaf",
            title: nextStatus === "active" ? "Key enabled" : "Key disabled",
            message:
              data.aborted_requests > 0
                ? `${baseMessage} ${data.aborted_requests} in-flight request(s) were aborted.`
                : baseMessage,
          });
        },
        onError: (error) => {
          notifications.show({
            color: "ember",
            title: "Could not update key",
            message: error instanceof ApiError ? error.message : "Failed to update key.",
          });
        },
      },
    );
  };

  const setEnabled = (id: string, checked: boolean) => {
    if (checked) {
      apply(id, "active");
      return;
    }
    modals.openConfirmModal({
      title: "Disable key?",
      children: (
        <Text size="sm">
          Disabling this key immediately rejects new requests and aborts in-flight requests using it.
        </Text>
      ),
      labels: { confirm: "Disable key", cancel: "Cancel" },
      confirmProps: { color: "ember" },
      onConfirm: () => apply(id, "disabled"),
    });
  };

  return { setEnabled, pending: updateKey.isPending };
}
