import { NavLink, Outlet } from "react-router";
import type { InfoResponse } from "../api/types";
import { useResource, type Loader } from "../hooks/useResource";
import type { AppRoute } from "../routes";

const loadInfo: Loader<InfoResponse> = (api, signal) => api.info(signal);

function EnvironmentTag() {
  const [info] = useResource(loadInfo);
  if (info.state !== "ready") return null;
  const { environment, version, live_trading_supported } = info.data;
  return (
    <span className="topbar__env">
      <span>{environment}</span>
      <span className="topbar__version">v{version}</span>
      {/* The backend states this as a constant; the dashboard only echoes it. */}
      {live_trading_supported !== false && (
        <span className="badge badge--fail" role="alert">
          Backend reports an unexpected mode
        </span>
      )}
    </span>
  );
}

export function Layout({ routes }: { routes: AppRoute[] }) {
  return (
    <div className="shell">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <aside className="sidebar">
        <div className="brand">
          <span className="brand__mark" aria-hidden="true" />
          <span className="brand__name">Atlas AI</span>
        </div>
        <nav aria-label="Primary">
          <ul className="nav">
            {routes.map((route) => (
              <li key={route.path}>
                <NavLink
                  to={route.path}
                  end={route.path === "/"}
                  className={({ isActive }) => (isActive ? "nav__link is-active" : "nav__link")}
                >
                  {route.label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
      </aside>
      <div className="main">
        <header className="topbar">
          <span className="topbar__mode">Research and simulation only</span>
          <EnvironmentTag />
        </header>
        <main id="main" className="content" tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </div>
  );
}
