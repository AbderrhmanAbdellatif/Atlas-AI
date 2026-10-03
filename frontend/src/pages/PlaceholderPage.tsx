export function PlaceholderPage({
  title,
  purpose,
  needs,
}: {
  title: string;
  purpose: string;
  needs: string[];
}) {
  return (
    <div className="page">
      <header className="page__head">
        <h1 className="page__title">{title}</h1>
        <p className="page__lede">{purpose}</p>
      </header>
      <section className="panel placeholder" aria-label={`${title} status`}>
        <p>This page is not built yet. It needs a backend read that does not exist yet.</p>
        <p className="state__meta">Backend reads it will need:</p>
        <ul className="placeholder__needs">
          {needs.map((need) => (
            <li key={need}>
              <code>{need}</code>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
