import { HelpCircle } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Dialog } from "./Dialog";
import { cx } from "./ui";

/**
 * Page title row: what this page is for in one sentence, where its numbers come from, and a
 * "How to read this page" help panel (progressive disclosure: no onboarding screens).
 */
export function PageHeader({
  title,
  lead,
  tags,
  actions,
  help,
  className,
}: {
  title: string;
  lead: ReactNode;
  tags?: ReactNode;
  actions?: ReactNode;
  help?: { title?: string; body: ReactNode };
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <header className={cx("flex flex-wrap items-end justify-between gap-x-6 gap-y-2 border-b border-line bg-surface px-5 py-3", className)}>
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-[17px] font-semibold text-ink">{title}</h1>
          {tags}
        </div>
        <p className="mt-0.5 max-w-[80ch] text-[13px] text-ink-2">{lead}</p>
      </div>
      <div className="flex items-center gap-2">
        {actions}
        {help && (
          <>
            <button
              type="button"
              onClick={() => setOpen(true)}
              className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-md)] px-2 text-[12.5px] text-ink-2 hover:bg-sunken hover:text-ink"
            >
              <HelpCircle className="size-4" aria-hidden />
              How to read this page
            </button>
            <Dialog open={open} onClose={() => setOpen(false)} title={help.title ?? title} width="max-w-xl">
              <div className="space-y-3 text-[13px] leading-relaxed text-ink-2">{help.body}</div>
            </Dialog>
          </>
        )}
      </div>
    </header>
  );
}
