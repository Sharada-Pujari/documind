import type { ButtonHTMLAttributes, ReactNode } from "react";

type Variant = "primary" | "secondary" | "danger" | "ghost";

const VARIANTS: Record<Variant, string> = {
  primary:
    "bg-gradient-to-r from-accent-2 to-accent text-white shadow-[0_0_20px_-6px] shadow-accent/60 hover:brightness-110 disabled:from-panel-2 disabled:to-panel-2 disabled:text-faint disabled:shadow-none",
  secondary:
    "border border-line-strong bg-panel-2 text-ink-2 hover:border-accent/50 hover:text-ink disabled:text-faint disabled:hover:border-line-strong",
  danger:
    "border border-rose-400/30 bg-transparent text-rose-700 hover:bg-rose-500/10 disabled:text-rose-400/40",
  ghost: "text-muted hover:bg-ink/5 hover:text-ink disabled:text-faint",
};

export function Button({
  variant = "primary",
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return (
    <button
      {...props}
      className={`inline-flex items-center justify-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium transition focus:outline-none focus-visible:ring-2 focus-visible:ring-accent disabled:cursor-not-allowed ${VARIANTS[variant]} ${className}`}
    />
  );
}

export function Spinner({ label }: { label?: string }) {
  return (
    <span className="inline-flex items-center gap-2 text-sm text-muted" role="status">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-line-strong border-t-accent" aria-hidden />
      {label}
    </span>
  );
}

type Tone = "error" | "warning" | "info" | "success";

const TONES: Record<Tone, string> = {
  error: "border-rose-400/30 bg-rose-500/10 text-rose-800",
  warning: "border-amber-400/30 bg-amber-500/10 text-amber-800",
  info: "border-sky-400/30 bg-sky-500/10 text-sky-800",
  success: "border-emerald-400/30 bg-emerald-500/10 text-emerald-800",
};

export function Banner({ tone, title, children }: { tone: Tone; title?: string; children?: ReactNode }) {
  return (
    <div role={tone === "error" ? "alert" : "status"} className={`rounded-lg border px-4 py-3 text-sm ${TONES[tone]}`}>
      {title && <p className="font-semibold">{title}</p>}
      {children && <div className={title ? "mt-0.5" : ""}>{children}</div>}
    </div>
  );
}

const BADGES: Record<string, { box: string; dot: string }> = {
  ready: { box: "bg-emerald-500/10 text-emerald-700", dot: "bg-emerald-400" },
  good: { box: "bg-emerald-500/10 text-emerald-700", dot: "bg-emerald-400" },
  pending: { box: "bg-ink/5 text-muted", dot: "bg-faint" },
  processing: { box: "bg-sky-500/10 text-sky-700", dot: "bg-sky-400 animate-pulse" },
  failed: { box: "bg-rose-500/10 text-rose-700", dot: "bg-rose-400" },
  warn: { box: "bg-amber-500/10 text-amber-700", dot: "bg-amber-400" },
  neutral: { box: "bg-ink/5 text-muted", dot: "bg-faint" },
};

export function Badge({ kind = "neutral", children }: { kind?: string; children: ReactNode }) {
  const style = BADGES[kind] ?? BADGES.neutral;
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium ${style.box}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${style.dot}`} aria-hidden />
      {children}
    </span>
  );
}

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <section
      className={`rounded-xl border border-line bg-panel p-5 shadow-[0_8px_30px_-12px_rgb(15_26_51/0.10)] ${className}`}
    >
      {children}
    </section>
  );
}

export function PageTitle({ title, subtitle }: { title: string; subtitle?: string }) {
  return (
    <header className="mb-5">
      <h1 className="text-2xl font-semibold tracking-tight text-ink">{title}</h1>
      {subtitle && <p className="mt-1 text-sm text-muted">{subtitle}</p>}
    </header>
  );
}

/** First letters of an e-mail's local part, for the avatar circle. */
export function initials(email: string | undefined): string {
  const name = (email ?? "?").split("@")[0].replace(/[^a-zA-Z0-9]+/g, " ").trim();
  const parts = name.split(" ").filter(Boolean);
  const letters = parts.length > 1 ? parts[0][0] + parts[1][0] : name.slice(0, 2);
  return (letters || "?").toUpperCase();
}

export function Avatar({ email, name, size = 32 }: { email?: string; name?: string; size?: number }) {
  return (
    <span
      aria-hidden
      style={{ width: size, height: size }}
      className="inline-flex shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-accent-2 to-accent text-xs font-semibold text-white"
    >
      {initials(name || email)}
    </span>
  );
}

/** Minimal inline icon set (24x24, stroke). Decorative: always aria-hidden. */
const ICON_PATHS = {
  chat: "M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.6A8 8 0 1 1 21 12Z",
  documents: "M7 3h7l5 5v13H7V3Zm7 0v5h5M10 13h6M10 17h6",
  compare: "M9 3v18M15 3v18M4 8h5M15 16h5M4 16h5M15 8h5",
  evaluation: "M4 20V10m6 10V4m6 16v-7m5 7H3",
  logout: "M15 17l5-5-5-5M20 12H9m4 9H5V3h8",
  plus: "M12 5v14M5 12h14",
  spark:
    "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Zm7 12 .9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15Z",
  send: "M5 12 20 4l-4 16-4.5-6.5L5 12Zm6.5 1.5L20 4",
  stop: "M7 7h10v10H7z",
  filter: "M4 5h16l-6 8v6l-4-2v-4L4 5Z",
  trash: "M5 7h14M10 11v6m4-6v6M8 7l1-3h6l1 3m1 0-1 13H8L7 7",
  edit: "M4 20h4L19 9l-4-4L4 16v4Zm9-13 4 4",
  upload: "M12 16V4m0 0L7 9m5-5 5 5M5 20h14",
  file: "M7 3h7l5 5v13H7V3Zm7 0v5h5",
  chevronLeft: "M15 18l-6-6 6-6",
  chevronRight: "M9 18l6-6-6-6",
  history: "M12 8v5l3 2M3 12a9 9 0 1 0 3-6.7L3 8m0-4v4h4",
  overview: "M4 4h7v7H4V4Zm9 0h7v4h-7V4Zm0 8h7v8h-7v-8ZM4 15h7v5H4v-5Z",
  users:
    "M16 19v-1.5a3.5 3.5 0 0 0-3.5-3.5h-5A3.5 3.5 0 0 0 4 17.5V19M10 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm10 8v-1.5a3.5 3.5 0 0 0-2.5-3.35M15 5.2a3 3 0 0 1 0 5.6",
  settings: "M4 7h10M18 7h2M4 17h2M10 17h10M14 4v6M8 14v6",
  check: "M5 13l4 4L19 7",
  profile: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm-7 8a7 7 0 0 1 14 0",
  close: "M6 6l12 12M18 6 6 18",
  refresh: "M20 11a8 8 0 0 0-14.9-3M4 4v4h4M4 13a8 8 0 0 0 14.9 3M20 20v-4h-4",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14Zm9 3-4.5-4.5",
  lock: "M6 11h12v9H6v-9Zm2 0V8a4 4 0 0 1 8 0v3",
  shield: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6l8-3Z",
} as const;

export type IconName = keyof typeof ICON_PATHS;

export function Icon({ name, className = "h-4 w-4" }: { name: IconName; className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden
    >
      <path d={ICON_PATHS[name]} />
    </svg>
  );
}

export function Logo({ large = false, compact = false }: { large?: boolean; compact?: boolean }) {
  return (
    <span className="flex items-center gap-2.5">
      <span
        className={`flex shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-accent-2 to-accent text-white shadow-md shadow-accent/30 ${
          large ? "h-11 w-11" : "h-8 w-8"
        }`}
      >
        <Icon name="spark" className={large ? "h-6 w-6" : "h-4 w-4"} />
      </span>
      <span
        className={`whitespace-nowrap font-semibold tracking-tight text-ink ${large ? "text-2xl" : "text-base"} ${
          compact
            ? "opacity-0 transition-opacity duration-200 group-hover/side:opacity-100 group-focus-within/side:opacity-100"
            : ""
        }`}
      >
        DocuMind AI
      </span>
    </span>
  );
}

/** Shared look for text inputs, selects and textareas on dark surfaces. */
export const INPUT_CLASS =
  "rounded-lg border border-line-strong bg-panel-2 px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/30";

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** A headline number with a label. Used for the dashboard KPIs: the value always comes from the API. */
export function StatCard({
  label,
  value,
  hint,
  tone = "neutral",
  icon,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "neutral" | "good" | "warn" | "bad";
  icon?: IconName;
}) {
  const accent = {
    neutral: "bg-accent/10 text-accent",
    good: "bg-emerald-500/10 text-emerald-700",
    warn: "bg-amber-500/10 text-amber-700",
    bad: "bg-rose-500/10 text-rose-700",
  }[tone];
  return (
    <Card className="!p-4">
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs font-medium uppercase tracking-wider text-muted">{label}</p>
        {icon && (
          <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${accent}`}>
            <Icon name={icon} className="h-4 w-4" />
          </span>
        )}
      </div>
      <p className="mt-2 text-3xl font-semibold tracking-tight text-ink">{value}</p>
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </Card>
  );
}

export function EmptyState({ title, children, icon = "file" }: { title: string; children?: ReactNode; icon?: IconName }) {
  return (
    <div className="flex flex-col items-center px-4 py-10 text-center">
      <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-panel-2 text-faint">
        <Icon name={icon} className="h-5 w-5" />
      </span>
      <p className="mt-3 text-sm font-medium text-ink">{title}</p>
      {children && <div className="mt-1 max-w-sm text-sm text-muted">{children}</div>}
    </div>
  );
}

export function SectionTitle({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="mb-3 flex items-center justify-between gap-2">
      <h2 className="text-sm font-semibold uppercase tracking-wide text-muted">{children}</h2>
      {action}
    </div>
  );
}

/** Table header cell with the shared look. */
export const TH = "pb-2 pr-4 text-xs font-medium uppercase tracking-wider text-muted";

export function formatNumber(value: number): string {
  return value.toLocaleString();
}

/** "3 minutes ago", "2 days ago" ... for activity feeds. Falls back to the date for anything older than a month. */
export function timeAgo(iso: string, now: number = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (seconds < 45) return "just now";
  const units: [number, string][] = [
    [60 * 60, "minute"],
    [60 * 60 * 24, "hour"],
    [60 * 60 * 24 * 30, "day"],
  ];
  const sizes = [60, 3600, 86400];
  for (let i = 0; i < units.length; i++) {
    if (seconds < units[i][0]) {
      const n = Math.max(1, Math.round(seconds / sizes[i]));
      return `${n} ${units[i][1]}${n === 1 ? "" : "s"} ago`;
    }
  }
  return new Date(iso).toLocaleDateString();
}
