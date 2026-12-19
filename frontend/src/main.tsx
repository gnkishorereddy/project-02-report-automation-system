import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import * as Tooltip from "@radix-ui/react-tooltip";
import { MotionConfig } from "motion/react";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { Toaster } from "sonner";
import { App } from "./App";
import "./styles.css";

const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 8000, retry: false } } });
createRoot(document.getElementById("root")!).render(
  <StrictMode><BrowserRouter basename="/app"><QueryClientProvider client={queryClient}>
    <MotionConfig reducedMotion="user"><Tooltip.Provider delayDuration={450}><App /><Toaster closeButton position="bottom-right" /></Tooltip.Provider></MotionConfig>
  </QueryClientProvider></BrowserRouter></StrictMode>
);
