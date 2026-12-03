import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/plus-jakarta-sans";
import "./index.css";
import { ToastProvider } from "@/components/ui/toast";
import { AppearanceProvider, SessionProvider } from "@/lib/session";
import { App } from "./App";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AppearanceProvider>
      <ToastProvider>
        <SessionProvider>
          <App />
        </SessionProvider>
      </ToastProvider>
    </AppearanceProvider>
  </StrictMode>,
);
