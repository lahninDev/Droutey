import { createBrowserRouter, Navigate } from "react-router-dom";

import { AppShell } from "./components/AppShell";
import { DashboardPage } from "./pages/DashboardPage";
import { LoginPage } from "./pages/LoginPage";

// Pages other than the dashboard and login load on first visit (T-904), keeping the initial bundle smaller.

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
      { path: "providers", lazy: async () => ({ Component: (await import("./pages/ProvidersPage")).ProvidersPage }) },
      {
        path: "providers/:id",
        lazy: async () => ({ Component: (await import("./pages/ProviderDetailPage")).ProviderDetailPage }),
      },
      { path: "keys", lazy: async () => ({ Component: (await import("./pages/KeysPage")).KeysPage }) },
      { path: "keys/:id", lazy: async () => ({ Component: (await import("./pages/KeyDetailPage")).KeyDetailPage }) },
      { path: "activity", lazy: async () => ({ Component: (await import("./pages/ActivityPage")).ActivityPage }) },
      { path: "settings", lazy: async () => ({ Component: (await import("./pages/SettingsPage")).SettingsPage }) },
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
