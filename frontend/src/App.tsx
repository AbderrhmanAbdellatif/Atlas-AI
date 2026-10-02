import { Route, Routes } from "react-router";
import { Layout } from "./components/Layout";
import { NotFoundPage } from "./pages/NotFoundPage";
import { ROUTES } from "./routes";

export function App() {
  return (
    <Routes>
      <Route element={<Layout routes={ROUTES} />}>
        {ROUTES.map((route) =>
          route.path === "/" ? (
            <Route key={route.path} index element={route.element} />
          ) : (
            <Route key={route.path} path={route.path} element={route.element} />
          ),
        )}
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
