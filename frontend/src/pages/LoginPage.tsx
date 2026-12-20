import { Box, Button, Card, Center, Group, PasswordInput, Stack } from "@mantine/core";
import { useForm } from "@mantine/form";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiError } from "../api/client";
import { useLoginMutation } from "../api/queries";
import { ColorSchemeToggle } from "../components/ColorSchemeToggle";
import { Wordmark } from "../components/Wordmark";

/** Decorative flow lines behind the card (stroke var(--dr-flow), very faint). */
function FlowPattern() {
  return (
    <svg
      aria-hidden="true"
      focusable="false"
      width="100%"
      height="100%"
      viewBox="0 0 1200 800"
      preserveAspectRatio="xMidYMid slice"
      style={{ position: "absolute", inset: 0, opacity: 0.06, pointerEvents: "none" }}
    >
      <g fill="none" stroke="var(--dr-flow)" strokeWidth="2" strokeLinecap="round">
        <path d="M-50 180 C 200 80, 400 320, 650 220 S 1050 120, 1250 240" />
        <path d="M-50 320 C 220 220, 420 460, 680 360 S 1060 260, 1250 380" />
        <path d="M-50 460 C 240 360, 440 600, 700 500 S 1070 400, 1250 520" />
        <path d="M-50 600 C 260 500, 460 740, 720 640 S 1080 540, 1250 660" />
        <path d="M-50 740 C 280 640, 480 880, 740 780 S 1090 680, 1250 800" />
      </g>
    </svg>
  );
}

export function LoginPage() {
  const navigate = useNavigate();
  const login = useLoginMutation();
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [visible, setVisible] = useState(false);
  const form = useForm({
    initialValues: { password: "" },
    validate: {
      password: (value) => (value.length === 0 ? "Password is required." : null),
    },
  });

  const handleSubmit = form.onSubmit((values) => {
    setErrorMessage(null);
    login.mutate(values, {
      onSuccess: () => {
        navigate("/", { replace: true });
      },
      onError: (error) => {
        setErrorMessage(error instanceof ApiError ? error.message : "Login failed.");
      },
    });
  });

  const fieldProps = form.getInputProps("password");

  return (
    <Box pos="relative" mih="100vh" bg="var(--dr-bg)" style={{ overflow: "hidden" }}>
      <FlowPattern />
      <Group pos="absolute" top={12} right={12} style={{ zIndex: 1 }}>
        <ColorSchemeToggle />
      </Group>
      <Center mih="100vh" p="md" pos="relative">
        <Card w="100%" maw={420} p="xl" shadow="sm">
          <Stack gap="xl">
            <Wordmark size="lg" withTagline />
            <form onSubmit={handleSubmit} noValidate>
              <Stack gap="md">
                <PasswordInput
                  label="Admin password"
                  autoComplete="current-password"
                  autoFocus
                  visible={visible}
                  onVisibilityChange={setVisible}
                  visibilityToggleButtonProps={{ "aria-label": visible ? "Hide password" : "Show password" }}
                  {...fieldProps}
                  error={errorMessage ?? fieldProps.error}
                />
                <Button type="submit" fullWidth size="md" loading={login.isPending}>
                  Log in
                </Button>
              </Stack>
            </form>
          </Stack>
        </Card>
      </Center>
    </Box>
  );
}
