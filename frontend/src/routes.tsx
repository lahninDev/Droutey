import { createBrowserRouter, Navigate } from "react-router-dom";

import { AppShell } from "./components/AppShell";
import { ActivityPage } from "./pages/ActivityPage";
import { DashboardPage } from "./pages/DashboardPage";
import { KeyDetailPage } from "./pages/KeyDetailPage";
import { KeysPage } from "./pages/KeysPage";
import { LoginPage } from "./pages/LoginPage";
import { ProviderDetailPage } from "./pages/ProviderDetailPage";
import { ProvidersPage } from "./pages/ProvidersPage";
import { SettingsPage } from "./pages/SettingsPage";

export const router = createBrowserRouter([
  {
    path: "/login",
    element: <LoginPage />,
  },
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: <DashboardPage /> },
      { path: "providers", element: <ProvidersPage /> },
      { path: "providers/:id", element: <ProviderDetailPage /> },
      { path: "keys", element: <KeysPage /> },
      { path: "keys/:id", element: <KeyDetailPage /> },
      { path: "activity", element: <ActivityPage /> },
      { path: "settings", element: <SettingsPage /> },
    ],
  },
  // Dev-only component gallery (UI_REDESIGN §6); the dynamic import is dropped from production builds.
  ...(import.meta.env.DEV
    ? [
        {
          path: "/__design",
          lazy: async () => {
            const { DesignPreviewPage } = await import("./pages/DesignPreviewPage");
            return { Component: DesignPreviewPage };
          },
        },
      ]
    : []),
  {
    path: "*",
    element: <Navigate to="/" replace />,
  },
]);
