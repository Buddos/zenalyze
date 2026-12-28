import { createRoot } from "react-dom/client";
import App from "./App.tsx";
import "./index.css";
import { initializeZenaTheme } from "./lib/theme-preference";

initializeZenaTheme();
createRoot(document.getElementById("root")!).render(<App />);
