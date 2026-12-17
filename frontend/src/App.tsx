import { useEffect, useState, type ReactNode } from "react";

import type { User } from "./api/types";
import { AppShell } from "./components/AppShell";
import { Spinner } from "./components/ui";
import { resolveRoute, type ParsedHash } from "./lib/routes";
import { AdminAnalyticsPage } from "./pages/admin/AnalyticsPage";
import { AdminDocumentsPage } from "./pages/admin/DocumentsPage";
import { AdminEmployeesPage } from "./pages/admin/EmployeesPage";
import { AdminOverviewPage } from "./pages/admin/OverviewPage";
import { AdminSettingsPage } from "./pages/admin/SettingsPage";
import { ComparePage } from "./pages/ComparePage";
import { EmployeeChatPage } from "./pages/employee/ChatPage";
import { EmployeeDocumentsPage } from "./pages/employee/DocumentsPage";
import { EmployeeHistoryPage } from "./pages/employee/HistoryPage";
import { EmployeeOverviewPage } from "./pages/employee/OverviewPage";
import { EvaluationPage } from "./pages/EvaluationPage";
import { LoginPage } from "./pages/LoginPage";
import { ProfilePage } from "./pages/ProfilePage";
import { AuthProvider, useAuth } from "./state/auth";

/** The current address resolved against the signed-in role. An address the role may not open is replaced (not
 *  just hidden) by that role's home page, so back/forward and typed URLs cannot reach another role's screens. */
function useRoute(user: User): ParsedHash {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const onHash = () => setHash(window.location.hash);
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const resolved = resolveRoute(hash, user.role);
  useEffect(() => {
    if (resolved.redirected) window.location.replace(`#${resolved.path}`);
  }, [resolved.redirected, resolved.path]);
  return resolved;
}

function page(user: User, route: ParsedHash): ReactNode {
  if (user.role === "admin") {
    switch (route.path) {
      case "/admin/overview":
        return <AdminOverviewPage />;
      case "/admin/documents":
        return <AdminDocumentsPage />;
      case "/admin/employees":
        return <AdminEmployeesPage />;
      case "/admin/analytics":
        return <AdminAnalyticsPage />;
      case "/admin/compare":
        return <ComparePage />;
      case "/admin/evaluation":
        return <EvaluationPage />;
      case "/admin/settings":
        return <AdminSettingsPage />;
    }
    return null;
  }
  switch (route.path) {
    case "/employee/overview":
      return <EmployeeOverviewPage user={user} />;
    case "/employee/chat":
      return <EmployeeChatPage params={route.params} />;
    case "/employee/documents":
      return <EmployeeDocumentsPage />;
    case "/employee/history":
      return <EmployeeHistoryPage />;
    case "/employee/profile":
      return <ProfilePage />;
  }
  return null;
}

function Shell({ user }: { user: User }) {
  const { signOut } = useAuth();
  const route = useRoute(user);
  return (
    <AppShell user={user} path={route.path} onSignOut={() => void signOut()}>
      {page(user, route)}
    </AppShell>
  );
}

function Gate() {
  const { user, loading } = useAuth();
  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <Spinner label="Loading..." />
      </div>
    );
  }
  return user ? <Shell user={user} /> : <LoginPage />;
}

export default function App() {
  return (
    <AuthProvider>
      <Gate />
    </AuthProvider>
  );
}
