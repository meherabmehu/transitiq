import { Lock } from "lucide-react";
import type { ReactNode } from "react";
import type { Role } from "@/api/types";
import { ROLE_LABEL, useAuth } from "@/app/session";
import { cx } from "./ui";

/**
 * Shows children only to the roles that the backend accepts for the action. Others see why the
 * control is missing. This is presentation only: the server authorises every request.
 */
export function RequireRole({ role, children, action, className }: { role: Role | Role[]; children?: ReactNode; action: string; className?: string }) {
  const auth = useAuth();
  if (auth.can(role)) return <>{children}</>;
  const roles = (Array.isArray(role) ? role : [role]).filter((r) => r !== "admin");
  const who = roles.length ? roles.map((r) => ROLE_LABEL[r].toLowerCase()).join(" or ") : "administrator";
  return (
    <div className={cx("flex items-start gap-2 rounded-[var(--radius-md)] border border-dashed border-line-strong bg-surface-2 px-3 py-2.5 text-[12.5px] text-ink-2", className)}>
      <Lock className="mt-0.5 size-3.5 shrink-0 text-ink-3" aria-hidden />
      <span>
        {action} needs a {who} sign-in{roles.length ? " (or administrator)" : ""}. {auth.authenticated ? `You are signed in as ${ROLE_LABEL[auth.role].toLowerCase()}.` : "Use “Operator sign-in” at the top right."}
      </span>
    </div>
  );
}
