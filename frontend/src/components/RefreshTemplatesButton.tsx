import { Button } from "@mantine/core";
import { notifications } from "@mantine/notifications";

import { ApiError } from "../api/client";
import { useRefreshTemplatesMutation } from "../api/queries";

export function RefreshTemplatesButton() {
  const refreshTemplates = useRefreshTemplatesMutation();

  const handleClick = () => {
    refreshTemplates.mutate(undefined, {
      onSuccess: (data) => {
        notifications.show({
          title: "Templates refreshed",
          message: `Loaded ${data.providers.length} provider templates from ${data.source} (snapshot ${data.snapshot_date}). ${data.stale_notice}`,
        });
      },
      onError: (error) => {
        notifications.show({
          color: "ember",
          title: "Could not refresh templates",
          message:
            error instanceof ApiError
              ? error.message
              : "Failed to refresh templates from OpenCode's catalog.",
        });
      },
    });
  };

  return (
    <Button
      size="sm"
      variant="default"
      loading={refreshTemplates.isPending}
      onClick={handleClick}
    >
      Refresh templates
    </Button>
  );
}
