import { useEffect, useState } from "react";

import { StatusBar } from "./components/StatusBar";
import { Spinner } from "./components/ui";
import { ChatPage } from "./pages/ChatPage";
import { ComparePage } from "./pages/ComparePage";
import { DocumentsPage } from "./pages/DocumentsPage";
import { EvaluationPage } from "./pages/EvaluationPage";
import { LoginPage } from "./pages/LoginPage";
import { AuthProvider, useAuth } from "./state/auth";

const PAGES = [
  { id: "chat", label: "Chat" },
  { id: "documents", label: "Documents" },
  { id: "compare", label: "Compare" },
  { id: "evaluation", label: "Evaluation" },
] as const;
type PageId = (typeof PAGES)[number]["id"];

function currentPage(): PageId {
  const hash = window.location.hash.replace(/^#\/?/, "");
  return PAGES.find((p) => p.id === hash)?.id ?? "chat";
}

function Shell() {
  const { user, signOut } = useAuth();
  const [page, setPage] = useState<PageId>(currentPage);

  // The hash keeps the page across a refresh and makes the browser's back button work.
  useEffect(() => {
    const onHash = () => setPage(currentPage());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  return (
    <div className="mx-auto max-w-6xl px-4 pb-8">
      <header className="flex flex-wrap items-center gap-4 py-4">
        <span className="text-lg font-semibold tracking-tight">DocuMind AI</span>
        <nav aria-label="Main" className="flex gap-1">
          {PAGES.map((p) => (
            <a
              key={p.id}
              href={`#/${p.id}`}
              aria-current={page === p.id ? "page" : undefined}
              className={`rounded-lg px-3 py-1.5 text-sm font-medium ${
                page === p.id ? "bg-indigo-100 text-indigo-800" : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              {p.label}
            </a>
          ))}
        </nav>
        <div className="ml-auto flex items-center gap-4">
          <StatusBar />
          <span className="hidden text-sm text-slate-600 sm:inline">{user?.email}</span>
          <button type="button" onClick={signOut} className="text-sm font-medium text-slate-600 hover:text-slate-900">
            Sign out
          </button>
        </div>
      </header>
      <main>
        {page === "chat" && <ChatPage />}
        {page === "documents" && <DocumentsPage />}
        {page === "compare" && <ComparePage />}
        {page === "evaluation" && <EvaluationPage />}
      </main>
    </div>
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
  return user ? <Shell /> : <LoginPage />;
}

export default function App() {
  return (
    <AuthProvider>
      <Gate />
    </AuthProvider>
  );
}
