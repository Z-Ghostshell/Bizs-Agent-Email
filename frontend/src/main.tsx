import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App.tsx";
import { UiProvider } from "./contexts/UiProvider";
import "./index.css";
import { AuthProvider } from "./store/AuthProvider";
import { ImpersonationProvider } from "./store/ImpersonationProvider";
import { ThemeProvider } from "./contexts/ThemeProvider";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ThemeProvider>
      <BrowserRouter>
        <AuthProvider>
          <UiProvider>
            <ImpersonationProvider>
              <App />
            </ImpersonationProvider>
          </UiProvider>
        </AuthProvider>
      </BrowserRouter>
    </ThemeProvider>
  </React.StrictMode>,
);
