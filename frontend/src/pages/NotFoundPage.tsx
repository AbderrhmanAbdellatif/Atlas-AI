import { Link } from "react-router";

export function NotFoundPage() {
  return (
    <div className="page">
      <header className="page__head">
        <h1 className="page__title">Page not found</h1>
        <p className="page__lede">
          No dashboard page lives at this address. <Link to="/">Open the dashboard</Link>.
        </p>
      </header>
    </div>
  );
}
