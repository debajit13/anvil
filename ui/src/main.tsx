import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./App";
import "./board.css";

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}
if (import.meta.env.PROD && "serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch((problem: unknown) =>
    console.warn("offline page unavailable", problem));
}
requestAnimationFrame(() => document.documentElement.classList.remove("rv-pending"));
