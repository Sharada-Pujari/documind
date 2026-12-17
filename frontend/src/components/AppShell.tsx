import type { ReactNode } from "react";

import type { User } from "../api/types";
import { hrefFor, routesFor, type RouteDef } from "../lib/routes";
import { StatusBar } from "./StatusBar";
import { Avatar, Badge, Icon, Logo } from "./ui";

/** Sidebar text: invisible while the sidebar is collapsed, fades in when it opens. */
const SIDE_LABEL =
  "whitespace-nowrap opacity-0 transition-opacity duration-200 group-hover/side:opacity-100 group-focus-within/side:opacity-100";

function NavLink({ route, active, layout }: { route: RouteDef; active: boolean; layout: "side" | "top" }) {
  return (
    <a
      href={hrefFor(route.path)}
      title={route.label}
      aria-current={active ? "page" : undefined}
      className={
        layout === "side"
          ? `flex items-center gap-3 rounded-lg border px-4 py-2.5 text-sm font-medium transition ${
              active
                ? "border-accent/40 bg-accent/10 text-accent shadow-[0_0_20px_-8px] shadow-accent"
                : "border-transparent text-muted hover:bg-ink/5 hover:text-ink"
            }`
          : `flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-1.5 text-sm font-medium ${
              active ? "bg-accent/10 text-accent" : "text-muted hover:bg-ink/5"
            }`
      }
    >
      <Icon name={route.icon} className="h-[18px] w-[18px] shrink-0" />
      <span className={layout === "side" ? SIDE_LABEL : ""}>{route.label}</span>
    </a>
  );
}

/** The frame around every signed-in screen. Which links it shows is decided by the user's role only. */
export function AppShell({
  user,
  path,
  onSignOut,
  children,
}: {
  user: User;
  path: string;
  onSignOut: () => void;
  children: ReactNode;
}) {
  const routes = routesFor(user.role);
  const roleLabel = user.role === "admin" ? "Administrator" : "Employee";

  return (
    <div className="flex min-h-screen">
      {/* ------------------------------------------------------------ sidebar (desktop)
          A 68px icon rail that widens to 240px while the pointer (or keyboard focus) is inside it. It takes
          real layout space, so the page content resizes to fit instead of being covered. */}
      <div className="group/side sticky top-0 z-40 hidden h-screen w-[68px] shrink-0 transition-[width] duration-200 hover:w-60 focus-within:w-60 md:block">
        <aside className="flex h-full w-full flex-col overflow-hidden border-r border-line bg-sidebar px-2 py-5">
          <div className="px-2.5 pb-6">
            <Logo compact />
          </div>
          <nav aria-label={`${roleLabel} navigation`} className="flex flex-col gap-1">
            {routes.map((r) => (
              <NavLink key={r.path} route={r} active={path === r.path} layout="side" />
            ))}
          </nav>
          <div className="mt-auto space-y-2">
            <div className="max-h-0 overflow-hidden rounded-lg border border-transparent opacity-0 transition-all duration-200 group-hover/side:max-h-40 group-hover/side:border-line group-hover/side:bg-panel/60 group-hover/side:px-3 group-hover/side:py-2.5 group-hover/side:opacity-100 group-focus-within/side:max-h-40 group-focus-within/side:border-line group-focus-within/side:bg-panel/60 group-focus-within/side:px-3 group-focus-within/side:py-2.5 group-focus-within/side:opacity-100">
              <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-faint">System</p>
              <StatusBar />
            </div>
            <button
              type="button"
              onClick={onSignOut}
              title="Log out"
              className="flex w-full items-center gap-3 rounded-lg border border-transparent px-4 py-2.5 text-sm font-medium text-muted transition hover:bg-ink/5 hover:text-ink"
            >
              <Icon name="logout" className="h-[18px] w-[18px] shrink-0" />
              <span className={SIDE_LABEL}>Log out</span>
            </button>
            <div className="flex items-center gap-2.5 px-2.5 py-1">
              <Avatar name={user.name} email={user.email} />
              <div className={`min-w-0 flex-1 ${SIDE_LABEL}`}>
                <p className="truncate text-sm font-medium text-ink" title={user.name}>
                  {user.name}
                </p>
                <p className="truncate text-xs text-muted" title={user.email}>
                  {roleLabel}
                </p>
              </div>
            </div>
          </div>
        </aside>
      </div>

      <div className="flex min-w-0 flex-1 flex-col">
        {/* ---------------------------------------------------------- top bar (mobile) */}
        <header className="flex flex-wrap items-center gap-2 border-b border-line bg-sidebar/90 px-4 py-3 md:hidden">
          <Logo />
          <Badge kind={user.role === "admin" ? "processing" : "neutral"}>{roleLabel}</Badge>
          <button
            type="button"
            onClick={onSignOut}
            aria-label="Log out"
            className="ml-auto rounded-md p-1.5 text-muted hover:bg-ink/5 hover:text-ink"
          >
            <Icon name="logout" className="h-[18px] w-[18px]" />
          </button>
          <nav aria-label={`${roleLabel} navigation`} className="flex w-full gap-1 overflow-x-auto">
            {routes.map((r) => (
              <NavLink key={r.path} route={r} active={path === r.path} layout="top" />
            ))}
          </nav>
        </header>

        <main className="w-full min-w-0 flex-1 px-4 py-6 md:px-6 lg:px-8">{children}</main>
      </div>
    </div>
  );
}
