import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { start } from "./state/panel";
import "./styles/tokens.css";
import "./styles/base.css";

void start();
createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
