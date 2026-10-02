import type { ReactNode } from "react";

/** A titled region of the dashboard. ``source`` names the backend path it reads. */
export function Panel({
  title,
  source,
  actions,
  footer,
  className,
  children,
}: {
  title: string;
  source?: string;
  actions?: ReactNode;
  footer?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  const headingId = `panel-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
  return (
    <section className={`panel ${className ?? ""}`} aria-labelledby={headingId}>
      <header className="panel__head">
        <h2 id={headingId} className="panel__title">
          {title}
        </h2>
        {source && <code className="panel__source">{source}</code>}
        {actions}
      </header>
      <div className="panel__body">{children}</div>
      {footer && <footer className="panel__foot">{footer}</footer>}
    </section>
  );
}
