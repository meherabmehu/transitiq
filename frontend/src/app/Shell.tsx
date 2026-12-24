import {
  Activity,
  Ambulance,
  BarChart3,
  Bell,
  Clock3,
  FlaskConical,
  GitCompareArrows,
  LogIn,
  LogOut,
  Map as MapIcon,
  Menu,
  Route as RouteIcon,
  ShieldAlert,
  TrafficCone,
  X,
} from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { describeError } from "@/api/client";
import { useAlerts, useReplayClock } from "@/api/queries";
import { useWsStatus } from "@/api/ws";
import { Dialog } from "@/components/Dialog";
import { Button, Field, Notice, cx, inputClass } from "@/components/ui";
import { fmtDateTime } from "@/lib/format";
import { ROLE_LABEL, useAuth } from "./session";

export interface NavItem {
  to: string;
  label: string;
  icon: ReactNode;
  hint: string;
}

export const NAV: { group: string; items: NavItem[] }[] = [
  {
    group: "Operations",
    items: [
      { to: "/", label: "Command Center", icon: <MapIcon className="size-4" />, hint: "Network condition now" },
      { to: "/forecast", label: "Traffic Forecast", icon: <Activity className="size-4" />, hint: "Congestion in the next 30 minutes" },
      { to: "/incidents", label: "Incidents", icon: <TrafficCone className="size-4" />, hint: "Accidents, closures and works" },
    ],
  },
  {
    group: "Mobility",
    items: [
      { to: "/routes", label: "Route Planner", icon: <RouteIcon className="size-4" />, hint: "Compare routes for a trip" },
      { to: "/emergency", label: "Emergency Response", icon: <Ambulance className="size-4" />, hint: "Hospitals and emergency routes" },
    ],
  },
  {
    group: "Analysis",
    items: [
      { to: "/impact", label: "Network Impact Lab", icon: <GitCompareArrows className="size-4" />, hint: "Test a diversion before using it" },
      { to: "/twin", label: "Digital Twin", icon: <FlaskConical className="size-4" />, hint: "Today's routing vs TransitIQ" },
      { to: "/research", label: "Analytics & Research", icon: <BarChart3 className="size-4" />, hint: "Evidence, results and limits" },
    ],
  },
];

function Brand() {
  return (
    <Link to="/" className="flex items-center gap-2.5 px-4 py-4" aria-label="TransitIQ home">
      <svg viewBox="0 0 32 32" className="size-7" aria-hidden>
        <rect width="32" height="32" rx="6" fill="#16232b" />
        <path d="M7 22 L13 10 L19 18 L25 8" fill="none" stroke="#f3b23a" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
        <circle cx="25" cy="8" r="2.6" fill="#f6f5f1" />
      </svg>
      <div className="leading-tight">
        <div className="text-[15px] font-semibold tracking-tight text-ink">TransitIQ</div>
        <div className="text-[11px] text-ink-3">Dhaka mobility decision support</div>
      </div>
    </Link>
  );
}

function Nav({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <nav aria-label="Main" className="flex-1 overflow-y-auto px-2 pb-4">
      {NAV.map((g) => (
        <div key={g.group} className="mt-3">
          <div className="eyebrow px-2.5 pb-1">{g.group}</div>
          <ul>
            {g.items.map((it) => (
              <li key={it.to}>
                <NavLink
                  to={it.to}
                  end={it.to === "/"}
                  onClick={onNavigate}
                  className={({ isActive }) =>
                    cx(
                      "group flex items-start gap-2.5 rounded-[var(--radius-md)] px-2.5 py-2 text-[13.5px]",
                      isActive ? "bg-ink text-white" : "text-ink-2 hover:bg-sunken hover:text-ink",
                    )
                  }
                >
                  {({ isActive }) => (
                    <>
                      <span className={cx("mt-0.5", isActive ? "text-[#f3b23a]" : "text-ink-3 group-hover:text-ink-2")}>{it.icon}</span>
                      <span className="min-w-0">
                        <span className="block font-medium">{it.label}</span>
                        <span className={cx("block text-[11.5px]", isActive ? "text-white/70" : "text-ink-3")}>{it.hint}</span>
                      </span>
                    </>
                  )}
                </NavLink>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  );
}

function ConnectionPill() {
  const status = useWsStatus();
  const map = {
    open: { label: "Live updates on", dot: "bg-good", title: "Connected to the TransitIQ server; updates arrive as the replay clock advances." },
    connecting: { label: "Connecting", dot: "bg-caution", title: "Opening the live-update connection." },
    reconnecting: { label: "Reconnecting", dot: "bg-caution", title: "The live connection dropped. Pages refresh every 30 s meanwhile." },
    offline: { label: "Live updates off", dot: "bg-bad", title: "No live connection. Pages refresh every 30 s while the server is reachable." },
  }[status];
  return (
    <span className="inline-flex items-center gap-1.5 text-[12px] text-ink-2" title={map.title} role="status">
      <span className={cx("size-2 rounded-full", map.dot, status !== "open" && "ring-2 ring-offset-1 ring-offset-surface ring-current/10")} aria-hidden />
      {map.label}
    </span>
  );
}

function ReplayClockPill() {
  const { data, isError } = useReplayClock();
  return (
    <span
      className="inline-flex shrink-0 items-center gap-1.5 rounded-[var(--radius-md)] border border-line bg-surface-2 px-2 py-1 text-[12px] whitespace-nowrap text-ink-2"
      title="The replay clock of the synthetic V2.1 traffic history. It is not the real time in Dhaka."
    >
      <Clock3 className="size-3.5 text-ink-3" aria-hidden />
      <span className="hidden sm:inline">Replay time</span>
      <span className="num font-medium text-ink">{isError ? "unavailable" : data ? fmtDateTime(data.replay_time) : "…"}</span>
      {data && data.speed > 1 && <span className="text-ink-3">×{data.speed}</span>}
    </span>
  );
}

function AlertsButton() {
  const { data } = useAlerts();
  const urgent = (data ?? []).filter((a) => a.level === "critical" || a.level === "closed").length;
  const total = data?.length ?? 0;
  return (
    <Link
      to="/forecast#alerts"
      className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-md)] px-2 text-[12.5px] text-ink-2 hover:bg-sunken hover:text-ink"
      aria-label={`${total} active alerts, ${urgent} critical`}
    >
      <Bell className="size-4" aria-hidden />
      <span className="num">{total}</span>
      {urgent > 0 && (
        <span className="num rounded-[3px] bg-bad px-1 text-[11px] font-semibold whitespace-nowrap text-white">
          {urgent}
          <span className="hidden sm:inline"> critical</span>
        </span>
      )}
    </Link>
  );
}

function SignIn() {
  const auth = useAuth();
  const [open, setOpen] = useState(false);
  const [token, setTokenValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await auth.signIn(token);
      setTokenValue("");
      setOpen(false);
    } catch (err) {
      setError(describeError(err).body);
    } finally {
      setBusy(false);
    }
  }

  if (auth.authenticated) {
    return (
      <div className="flex items-center gap-2">
        <span className="hidden text-right leading-tight md:block">
          <span className="block text-[12.5px] font-medium text-ink">{ROLE_LABEL[auth.role]}</span>
          <span className="block text-[11px] text-ink-3">{auth.name}</span>
        </span>
        <Button size="sm" variant="ghost" icon={<LogOut className="size-3.5" aria-hidden />} onClick={auth.signOut}>
          Sign out
        </Button>
      </div>
    );
  }
  return (
    <>
      <span className="hidden text-[12px] text-ink-3 lg:inline">Viewing as public</span>
      <Button size="sm" variant="secondary" icon={<LogIn className="size-3.5" aria-hidden />} onClick={() => setOpen(true)} aria-label="Operator sign-in">
        <span className="hidden sm:inline">Operator sign-in</span>
        <span className="sm:hidden">Sign in</span>
      </Button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="Operator sign-in"
        description="Operators can create incidents, run what-if analyses, start simulations and request emergency routes. Everyone can view traffic, forecasts, routes and results without signing in."
      >
        <form onSubmit={submit} className="space-y-3">
          <Field label="Access token" htmlFor="token" error={error} hint="Issued by the person running the TransitIQ server. It stays in this browser tab only.">
            <input
              id="token"
              type="password"
              autoComplete="off"
              spellCheck={false}
              className={inputClass}
              value={token}
              onChange={(e) => setTokenValue(e.target.value)}
              autoFocus
            />
          </Field>
          {!auth.authConfigured && (
            <Notice tone="caution" title="Sign-in is not configured on this server">
              Operator actions are disabled until the server is started with access tokens.
            </Notice>
          )}
          <div className="flex justify-end gap-2 pt-1">
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button variant="primary" type="submit" busy={busy}>
              Sign in
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}

export function Shell() {
  const [menuOpen, setMenuOpen] = useState(false);
  const auth = useAuth();
  const location = useLocation();
  const current = NAV.flatMap((g) => g.items).find((i) => (i.to === "/" ? location.pathname === "/" : location.pathname.startsWith(i.to)));

  return (
    <div className="flex h-full min-h-0">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded focus:bg-surface focus:px-3 focus:py-2">
        Skip to content
      </a>
      {/* desktop sidebar */}
      <aside className="hidden w-[232px] shrink-0 flex-col border-r border-line bg-surface lg:flex">
        <Brand />
        <Nav />
        <div className="border-t border-line px-4 py-3 text-[11.5px] leading-snug text-ink-3">
          Traffic figures come from a calibrated <strong className="font-medium text-ink-2">synthetic</strong> model of 517 Dhaka road segments.
          Map geometry and facilities are real OpenStreetMap data.
        </div>
      </aside>

      {/* mobile drawer */}
      {menuOpen && (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
          <div className="absolute inset-0 bg-ink/30" onClick={() => setMenuOpen(false)} />
          <aside className="absolute inset-y-0 left-0 flex w-[272px] flex-col bg-surface shadow-[var(--shadow-pop)]">
            <div className="flex items-center justify-between pr-2">
              <Brand />
              <button type="button" aria-label="Close navigation" className="rounded p-2 text-ink-3 hover:bg-sunken" onClick={() => setMenuOpen(false)}>
                <X className="size-5" />
              </button>
            </div>
            <Nav onNavigate={() => setMenuOpen(false)} />
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex h-12 shrink-0 items-center gap-3 border-b border-line bg-surface px-3 lg:px-5">
          <button type="button" className="rounded p-1.5 text-ink-2 hover:bg-sunken lg:hidden" aria-label="Open navigation" onClick={() => setMenuOpen(true)}>
            <Menu className="size-5" />
          </button>
          <span className="truncate text-[13px] font-medium text-ink lg:hidden">{current?.label ?? "TransitIQ"}</span>
          <div className="flex flex-1 items-center gap-3">
            <ReplayClockPill />
            <span className="hidden md:inline">
              <ConnectionPill />
            </span>
          </div>
          <AlertsButton />
          <span className="h-5 w-px bg-line" aria-hidden />
          <SignIn />
        </div>
        {auth.expired && (
          <div className="flex items-center gap-2 border-b border-caution/30 bg-caution-soft px-5 py-2 text-[12.5px] text-ink">
            <ShieldAlert className="size-4 text-caution" aria-hidden />
            Your operator session ended (the server no longer accepts the token). You are viewing as public.
            <button type="button" className="ml-auto underline" onClick={auth.dismissExpired}>
              Dismiss
            </button>
          </div>
        )}
        <main id="main" className="flex min-h-0 flex-1 flex-col">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
