import { Text } from "@mantine/core";
import { modals } from "@mantine/modals";
import { notifications } from "@mantine/notifications";

import { ApiError } from "../api/client";
import { useUpdateProviderMutation } from "../api/queries";

/** Enable/disable a provider; disabling asks for confirmation first (it aborts in-flight requests). */
export function useProviderEnabled() {
  const updateProvider = useUpdateProviderMutation();

  const apply = (providerId: string, enabled: boolean) => {
    updateProvider.mutate(
      { providerId, body: { enabled } },
      {
        onSuccess: (result) => {
          if (!enabled) {
            notifications.show({
              color: result.aborted_requests > 0 ? "ochre" : undefined,
              message:
                result.aborted_requests > 0
                  ? `Provider disabled. ${result.aborted_requests} in-flight request(s) aborted.`
                  : "Provider disabled.",
            });
          } else {
            notifications.show({ message: "Provider enabled." });
          }
        },
        onError: (error) => {
          notifications.show({
            color: "ember",
            title: "Could not update provider",
            message: error instanceof ApiError ? error.message : "Failed to update provider.",
          });
        },
      },
    );
  };

  const setEnabled = (providerId: string, checked: boolean) => {
    if (!checked) {
      modals.openConfirmModal({
        title: "Disable provider?",
        children: (
          <Text size="sm">
            Disabling this provider aborts its in-flight requests and rejects new requests for its
            keys until it is enabled again.
          </Text>
        ),
        labels: { confirm: "Disable", cancel: "Cancel" },
        confirmProps: { color: "ember" },
        onConfirm: () => apply(providerId, false),
      });
    } else {
      apply(providerId, true);
    }
  };

  return { setEnabled, pending: updateProvider.isPending };
}
