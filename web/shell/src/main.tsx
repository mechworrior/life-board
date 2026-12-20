import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App, setupApp } from "./app-setup";
import { registerWorker } from "./offline/worker";
import "./index.css";

const app = setupApp();
if (import.meta.env.PROD) registerWorker(); // sw.js exists only in a build

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");

createRoot(root).render(
  <StrictMode>
    <App app={app} />
  </StrictMode>,
);
