import { useState, type FormEvent } from "react";

import { changePassword, errorMessage } from "../api/client";
import { Badge, Banner, Button, Card, formatDate, INPUT_CLASS, PageTitle } from "../components/ui";
import { useAuth } from "../state/auth";

/** Account details and password change. Shared by both roles (administrators reach it under Settings). */
export function ProfileCards() {
  const { user, replaceToken } = useAuth();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  if (!user) return null;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setDone(false);
    if (next !== again) {
      setError("The new passwords do not match.");
      return;
    }
    setBusy(true);
    try {
      replaceToken(await changePassword(current, next));
      setCurrent("");
      setNext("");
      setAgain("");
      setDone(true);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const rows: [string, string][] = [
    ["Name", user.name],
    ["Email", user.email],
    ["Department", user.department ?? "Not set"],
    ["Member since", formatDate(user.created_at)],
  ];

  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <Card>
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-muted">Account</h2>
          <Badge kind={user.role === "admin" ? "processing" : "neutral"}>{user.role === "admin" ? "Administrator" : "Employee"}</Badge>
        </div>
        <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm">
          {rows.map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-muted">{label}</dt>
              <dd className="min-w-0 truncate text-ink" title={value}>
                {value}
              </dd>
            </div>
          ))}
        </dl>
        <p className="mt-4 text-xs text-muted">
          {user.role === "admin"
            ? "Your role is stored on the server and can only be changed from the server."
            : "Your name and department are managed by an administrator."}
        </p>
      </Card>

      <Card>
        <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-muted">Change password</h2>
        <form onSubmit={submit} className="space-y-3" aria-label="Change password">
          {error && <Banner tone="error">{error}</Banner>}
          {done && <Banner tone="success">Password changed. Your other sessions were signed out.</Banner>}
          <label className="block text-sm font-medium text-ink-2">
            Current password
            <input
              type="password"
              required
              autoComplete="current-password"
              value={current}
              onChange={(e) => setCurrent(e.target.value)}
              className={`mt-1 w-full ${INPUT_CLASS}`}
            />
          </label>
          <label className="block text-sm font-medium text-ink-2">
            New password
            <input
              type="password"
              required
              minLength={8}
              maxLength={128}
              autoComplete="new-password"
              value={next}
              onChange={(e) => setNext(e.target.value)}
              className={`mt-1 w-full ${INPUT_CLASS}`}
            />
            <span className="mt-1 block text-xs font-normal text-muted">At least 8 characters.</span>
          </label>
          <label className="block text-sm font-medium text-ink-2">
            Repeat new password
            <input
              type="password"
              required
              autoComplete="new-password"
              value={again}
              onChange={(e) => setAgain(e.target.value)}
              className={`mt-1 w-full ${INPUT_CLASS}`}
            />
          </label>
          <Button type="submit" disabled={busy || !current || !next || !again}>
            {busy ? "Saving..." : "Change password"}
          </Button>
        </form>
      </Card>
    </div>
  );
}

export function ProfilePage() {
  return (
    <div>
      <PageTitle title="Profile" subtitle="Your account details and password." />
      <ProfileCards />
    </div>
  );
}
