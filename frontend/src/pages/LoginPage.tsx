import { useEffect, useState, type FormEvent } from "react";

import { errorMessage, fetchAuthConfig } from "../api/client";
import { Banner, Button, Card, INPUT_CLASS, Icon, Logo } from "../components/ui";
import { useAuth } from "../state/auth";

const POINTS = [
  "Answers come only from documents you are allowed to read",
  "Every claim cites the document and page",
  "If the evidence isn't there, it says so",
];

/** One sign-in for everybody. Administrators and employees are told apart by the role stored in the database,
 *  and each lands on their own dashboard after signing in. */
export function LoginPage() {
  const { signIn, signUp } = useAuth();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [registration, setRegistration] = useState(false);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchAuthConfig()
      .then((config) => setRegistration(config.registration_enabled))
      .catch(() => setRegistration(false));
  }, []);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === "login") await signIn(email.trim(), password);
      else await signUp(name.trim(), email.trim(), password);
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };

  return (
    <main className="mx-auto flex min-h-screen max-w-5xl flex-col items-center justify-center gap-10 px-6 py-10 lg:flex-row lg:gap-16">
      <header className="max-w-md text-center lg:text-left">
        <div className="flex justify-center lg:justify-start">
          <Logo large />
        </div>
        <h1 className="mt-6 text-3xl font-semibold leading-tight tracking-tight text-ink sm:text-4xl">
          Grounded, cited answers from your company's documents.
        </h1>
        <ul className="mt-6 space-y-2.5 text-left text-sm text-ink-2">
          {POINTS.map((point) => (
            <li key={point} className="flex items-center gap-2.5">
              <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-accent/10 text-accent">
                <Icon name="spark" className="h-3 w-3" />
              </span>
              {point}
            </li>
          ))}
        </ul>
      </header>

      <Card className="w-full max-w-sm shadow-[0_0_60px_-20px] shadow-accent/40">
        <form onSubmit={submit} className="space-y-4" aria-label={mode === "login" ? "Sign in" : "Create account"}>
          <div>
            <h2 className="text-lg font-semibold">{mode === "login" ? "Sign in" : "Create your employee account"}</h2>
            <p className="mt-0.5 text-xs text-muted">
              {mode === "login"
                ? "Administrators and employees sign in here. You will be taken to your own dashboard."
                : "New accounts are always employee accounts. Administrators are set up by your company."}
            </p>
          </div>
          {error && <Banner tone="error">{error}</Banner>}
          {mode === "register" && (
            <label className="block text-sm font-medium text-ink-2">
              Full name
              <input
                type="text"
                required
                maxLength={120}
                autoComplete="name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className={`mt-1 w-full ${INPUT_CLASS}`}
              />
            </label>
          )}
          <label className="block text-sm font-medium text-ink-2">
            Email
            <input
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className={`mt-1 w-full ${INPUT_CLASS}`}
            />
          </label>
          <label className="block text-sm font-medium text-ink-2">
            Password
            <input
              type="password"
              required
              minLength={mode === "register" ? 8 : undefined}
              maxLength={128}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={`mt-1 w-full ${INPUT_CLASS}`}
            />
            {mode === "register" && <span className="mt-1 block text-xs font-normal text-muted">At least 8 characters.</span>}
          </label>
          <Button type="submit" className="w-full" disabled={busy}>
            {busy ? "Please wait..." : mode === "login" ? "Sign in" : "Create account"}
          </Button>
        </form>
        {registration && (
          <p className="mt-4 text-center text-sm text-muted">
            {mode === "login" ? "New employee?" : "Already have an account?"}{" "}
            <button
              type="button"
              className="font-medium text-accent hover:underline"
              onClick={() => {
                setMode(mode === "login" ? "register" : "login");
                setError(null);
              }}
            >
              {mode === "login" ? "Create an account" : "Sign in"}
            </button>
          </p>
        )}
      </Card>
    </main>
  );
}
