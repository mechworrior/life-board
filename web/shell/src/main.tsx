import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App, setupApp } from "./app-setup";
import "./index.css";

const app = setupApp();

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");

createRoot(root).render(
  <StrictMode>
    <App app={app} />
  </StrictMode>,
);
