import { Link, useParams } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { navItems } from "@/components/nav";
import { OfflineNotice } from "@/components/offline-notice";
import { useIsDesktop } from "@/hooks/use-is-desktop";
import { cn } from "@/lib/utils";
import { usePlugins, useVisiblePlugins } from "@/plugins-context";

const linkBase =
  "flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium text-foreground/70 transition-colors hover:bg-accent hover:text-accent-foreground";
const linkActive = "bg-accent text-accent-foreground";

function StaleApps() {
  const { isStale, refetch } = usePlugins();
  return isStale ? <OfflineNotice what="apps" onRetry={refetch} /> : null;
}

function PhoneLayout({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-screen">
      <header className="border-b px-4 py-3">
        <h1 className="text-lg font-semibold">Life-Board</h1>
      </header>
      <main className="space-y-4 p-4 pb-28">
        <StaleApps />
        {children}
      </main>
      <nav
        aria-label="Primary"
        className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-4 border-t bg-background pb-[env(safe-area-inset-bottom)]"
      >
        {navItems.map(({ to, label, icon: Icon, exact }) => (
          <Link
            key={to}
            to={to}
            activeOptions={{ exact }}
            className="flex flex-col items-center gap-1 py-2 text-xs font-medium text-foreground/60"
            activeProps={{ className: "text-foreground" }}
          >
            <Icon className="size-5" />
            {label}
          </Link>
        ))}
      </nav>
    </div>
  );
}

function DesktopLayout({ children }: { children: ReactNode }) {
  const { plugins } = useVisiblePlugins();
  const { id } = useParams({ strict: false });
  const inSidebar = plugins.some((p) => p.web.id === id);
  return (
    <div className="flex min-h-screen">
      <aside className="flex w-60 shrink-0 flex-col gap-6 border-r p-4">
        <h1 className="px-3 text-lg font-semibold">Life-Board</h1>
        <nav aria-label="Primary" className="flex flex-col gap-1">
          {navItems.map(({ to, label, icon: Icon, exact }) => (
            <Link
              key={to}
              to={to}
              // A plugin in the sidebar is the current page on /apps/<id>;
              // otherwise (e.g. mobile-only) Apps is.
              activeOptions={{
                exact: exact || (to === "/apps" && inSidebar),
              }}
              className={linkBase}
              activeProps={{ className: cn(linkBase, linkActive) }}
            >
              <Icon className="size-4" />
              {label}
            </Link>
          ))}
        </nav>
        {plugins.length > 0 && (
          <nav aria-label="Apps" className="flex flex-col gap-1">
            <p className="px-3 text-xs font-medium text-foreground/50 uppercase">
              Apps
            </p>
            {plugins.map(({ web, name }) => (
              <Link
                key={web.id}
                to="/apps/$id"
                params={{ id: web.id }}
                className={linkBase}
                activeProps={{ className: cn(linkBase, linkActive) }}
              >
                <web.icon className="size-4" />
                {name}
              </Link>
            ))}
          </nav>
        )}
      </aside>
      <main className="min-w-0 flex-1 space-y-4 p-8">
        <StaleApps />
        {children}
      </main>
    </div>
  );
}

export function AppLayout({ children }: { children: ReactNode }) {
  const isDesktop = useIsDesktop();
  return isDesktop ? (
    <DesktopLayout>{children}</DesktopLayout>
  ) : (
    <PhoneLayout>{children}</PhoneLayout>
  );
}
