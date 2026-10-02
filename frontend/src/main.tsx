import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";
import { App } from "./App";
import { createHttpApi } from "./api/client";
import { ApiProvider } from "./api/context";
import "./styles/global.css";

const root = document.getElementById("root");
if (root === null) throw new Error("index.html is missing #root.");

createRoot(root).render(
  <StrictMode>
    <ApiProvider api={createHttpApi()}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </ApiProvider>
  </StrictMode>,
);
