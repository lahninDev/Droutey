import {
  ActionIcon,
  Alert,
  AppShell as MantineAppShell,
  Box,
  Burger,
  Button,
  Group,
  Menu,
  NavLink,
  ScrollArea,
  Stack,
  Text,
} from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import {
  IconActivity,
  IconKey,
  IconLayoutDashboard,
  IconLogout,
  IconPlayerPause,
  IconServer2,
  IconSettings,
  IconUserCircle,
} from "@tabler/icons-react";
import type { ComponentType } from "react";
import { Link, NavLink as RouterNavLink, Outlet, useLocation, useNavigate } from "react-router-dom";

import { useLogoutMutation, useMetaQuery } from "../api/queries";
import { ColorSchemeToggle } from "./ColorSchemeToggle";
import { KillSwitch } from "./KillSwitch";
import { Logo } from "./Logo";
import { ProxyStatusPill } from "./ProxyStatusPill";
import { useKillSwitch } from "./useKillSwitch";
import { Wordmark } from "./Wordmark";

type IconType = ComponentType<{ size?: number; stroke?: number; "aria-hidden"?: boolean }>;

const NAV_ITEMS: ReadonlyArray<{ to: string; label: string; Icon: IconType }> = [
  { to: "/", label: "Dashboard", Icon: IconLayoutDashboard },
  { to: "/providers", label: "Providers", Icon: IconServer2 },
  { to: "/keys", label: "Keys", Icon: IconKey },
  { to: "/activity", label: "Activity", Icon: IconActivity },
  { to: "/settings", label: "Settings", Icon: IconSettings },
];

function isActivePath(pathname: string, to: string): boolean {
  if (to === "/") {
    return pathname === "/";
  }
  return pathname === to || pathname.startsWith(`${to}/`);
}

function SuspendedBanner() {
  const { enabled, resume, isUpdating } = useKillSwitch();
  if (enabled !== false) {
    return null;
  }
  return (
    <Alert
      color="ochre"
      variant="filled"
      radius={0}
      icon={<IconPlayerPause size={18} aria-hidden />}
      styles={{ body: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 12 } }}
    >
      <Group justify="space-between" gap="sm" wrap="wrap" w="100%">
        <Text size="sm" fw={600} c="inherit">
          Proxy suspended: all proxy requests are rejected.
        </Text>
        <Button size="xs" variant="white" color="dark" onClick={resume} loading={isUpdating}>
          Resume now
        </Button>
      </Group>
    </Alert>
  );
}

export function AppShell() {
  const [opened, { toggle, close }] = useDisclosure();
  const location = useLocation();
  const navigate = useNavigate();
  const logout = useLogoutMutation();
  const meta = useMetaQuery();

  const handleLogout = () => {
    logout.mutate(undefined, {
      onSettled: () => {
        navigate("/login", { replace: true });
      },
    });
  };

  return (
    <MantineAppShell
      header={{ height: 60 }}
      navbar={{ width: 248, breakpoint: "sm", collapsed: { mobile: !opened } }}
      padding={0}
    >
      <MantineAppShell.Header
        style={{ backgroundColor: "var(--dr-surface)", borderBottomColor: "var(--dr-border)" }}
      >
        <Group h="100%" px="md" justify="space-between" wrap="nowrap" gap="sm">
          <Group gap="sm" wrap="nowrap">
            <Burger opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" aria-label="Toggle navigation" />
            <Box hiddenFrom="sm">
              <Logo size={28} />
            </Box>
            <ProxyStatusPill />
          </Group>
          <Group gap="xs" wrap="nowrap">
            <KillSwitch />
            <Box visibleFrom="sm">
              <ColorSchemeToggle />
            </Box>
            <Menu position="bottom-end" width={200}>
              <Menu.Target>
                <ActionIcon variant="subtle" color="gray" size="lg" aria-label="Admin menu">
                  <IconUserCircle size={20} stroke={1.75} aria-hidden />
                </ActionIcon>
              </Menu.Target>
              <Menu.Dropdown>
                <Menu.Label>Admin</Menu.Label>
                <Menu.Item component={Link} to="/settings" leftSection={<IconSettings size={16} aria-hidden />}>
                  Settings
                </Menu.Item>
                <Menu.Item
                  color="ember"
                  leftSection={<IconLogout size={16} aria-hidden />}
                  onClick={handleLogout}
                  disabled={logout.isPending}
                >
                  Log out
                </Menu.Item>
              </Menu.Dropdown>
            </Menu>
          </Group>
        </Group>
      </MantineAppShell.Header>

      <MantineAppShell.Navbar
        p="md"
        style={{ backgroundColor: "var(--dr-surface-2)", borderRightColor: "var(--dr-border)" }}
      >
        <MantineAppShell.Section>
          <Box px={6} pt={4} pb="lg">
            <Wordmark withTagline />
          </Box>
        </MantineAppShell.Section>
        <MantineAppShell.Section grow component={ScrollArea}>
          <Stack gap={4} component="nav" aria-label="Main">
            {NAV_ITEMS.map(({ to, label, Icon }) => (
              <NavLink
                key={to}
                component={RouterNavLink}
                to={to}
                end={to === "/"}
                label={label}
                leftSection={<Icon size={18} stroke={1.75} aria-hidden />}
                active={isActivePath(location.pathname, to)}
                onClick={close}
                className="dr-nav-link"
              />
            ))}
          </Stack>
        </MantineAppShell.Section>
        <MantineAppShell.Section>
          <Group justify="space-between" px={6} pt="md">
            <Text size="xs" c="dimmed">
              {meta.data ? `v${meta.data.version}` : " "}
            </Text>
            <Box hiddenFrom="sm">
              <ColorSchemeToggle />
            </Box>
          </Group>
        </MantineAppShell.Section>
      </MantineAppShell.Navbar>

      <MantineAppShell.Main>
        <SuspendedBanner />
        <Box p={{ base: "md", sm: "lg" }} maw="var(--dr-content-max)" mx="auto">
          <Outlet />
        </Box>
      </MantineAppShell.Main>
    </MantineAppShell>
  );
}
