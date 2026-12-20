import { modals } from "@mantine/modals";
import { notifications } from "@mantine/notifications";
import { createElement } from "react";

import { ApiError } from "../api/client";
import { useSettingsQuery, useUpdateSettingsMutation } from "../api/queries";

function abortedText(count: number): string {
  return `${count} in-flight request${count === 1 ? "" : "s"} aborted.`;
}

/**
 * Global kill switch behaviour shared by the top-bar button and the suspended banner.
 * Suspending always asks for confirmation; resuming is immediate (API.md §3.3).
 */
export function useKillSwitch() {
  const settingsQuery = useSettingsQuery();
  const updateSettings = useUpdateSettingsMutation();
  const enabled = settingsQuery.data?.proxy_enabled;

  const apply = (proxyEnabled: boolean) => {
    updateSettings.mutate(
      { proxy_enabled: proxyEnabled },
      {
        onSuccess: (data) => {
          const count = data.aborted_requests;
          if (proxyEnabled) {
            notifications.show({
              title: "Proxy resumed",
              message: count > 0 ? `Proxy resumed. ${abortedText(count)}` : "Proxy resumed.",
              color: "leaf",
            });
          } else {
            notifications.show({
              title: "Proxy suspended",
              message: `Proxy suspended. ${abortedText(count)}`,
              color: "ochre",
            });
          }
        },
        onError: (error) => {
          notifications.show({
            title: "Kill switch failed",
            message: error instanceof ApiError ? error.message : "Could not update the proxy state.",
            color: "ember",
          });
        },
      },
    );
  };

  const resume = () => apply(true);

  const requestSuspend = () => {
    modals.openConfirmModal({
      title: "Suspend proxy",
      children: createElement(
        "p",
        { style: { margin: 0, fontSize: "var(--mantine-font-size-sm)" } },
        "All in-flight requests will be aborted and every new proxy request will be rejected until the proxy is resumed.",
      ),
      labels: { confirm: "Suspend", cancel: "Cancel" },
      confirmProps: { color: "ember" },
      onConfirm: () => apply(false),
    });
  };

  const toggle = () => {
    if (enabled === undefined) {
      return;
    }
    if (enabled) {
      requestSuspend();
    } else {
      resume();
    }
  };

  return {
    enabled,
    isError: settingsQuery.isError,
    isLoading: settingsQuery.isPending,
    isUpdating: updateSettings.isPending,
    toggle,
    resume,
    requestSuspend,
  };
}
