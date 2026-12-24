import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Component, Suspense, lazy, type ErrorInfo, type ReactNode } from "react";
import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import { ApiError } from "@/api/client";
import { Button, EmptyState, Loading } from "@/components/ui";
import { SessionProvider } from "./session";
import { Shell } from "./Shell";

const CommandCenter = lazy(() => import("@/pages/command/CommandCenter"));
const RoutePlanner = lazy(() => import("@/pages/routes/RoutePlanner"));
const Forecast = lazy(() => import("@/pages/forecast/Forecast"));
const Incidents = lazy(() => import("@/pages/incidents/Incidents"));
const Emergency = lazy(() => import("@/pages/emergency/Emergency"));
const ImpactLab = lazy(() => import("@/pages/impact/ImpactLab"));
const DigitalTwin = lazy(() => import("@/pages/twin/DigitalTwin"));
const Research = lazy(() => import("@/pages/research/Research"));

export function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: (count, err) => {
          if (err instanceof ApiError && (err.status === 401 || err.status === 403 || err.status === 404 || err.status === 422 || err.status === 501)) return false;
          return count < 2;
        },
        retryDelay: (n) => Math.min(8000, 1000 * 2 ** n),
        refetchOnWindowFocus: false,
      },
      mutations: { retry: 0 },
    },
  });
}

class PageBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    // Development aid only; nothing sensitive is in component errors.
    console.error("page error", error.message, info.componentStack?.split("\n")[1]);
  }
  render() {
    if (this.state.error) {
      return (
        <EmptyState
          className="m-auto"
          title="This page stopped working"
          body="A display error occurred. The rest of TransitIQ still works. Reloading the page usually fixes it."
          action={<Button onClick={() => window.location.reload()}>Reload page</Button>}
        />
      );
    }
    return this.props.children;
  }
}

function Page({ children }: { children: ReactNode }) {
  return (
    <PageBoundary>
      <Suspense fallback={<Loading label="Opening page" className="m-auto" />}>{children}</Suspense>
    </PageBoundary>
  );
}

function NotFound() {
  return (
    <EmptyState
      className="m-auto"
      title="Page not found"
      body="This address is not part of TransitIQ."
      action={
        <Link to="/" className="text-accent underline">
          Go to the Command Center
        </Link>
      }
    />
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route index element={<Page><CommandCenter /></Page>} />
        <Route path="routes" element={<Page><RoutePlanner /></Page>} />
        <Route path="forecast" element={<Page><Forecast /></Page>} />
        <Route path="incidents" element={<Page><Incidents /></Page>} />
        <Route path="emergency" element={<Page><Emergency /></Page>} />
        <Route path="impact" element={<Page><ImpactLab /></Page>} />
        <Route path="twin" element={<Page><DigitalTwin /></Page>} />
        <Route path="research" element={<Page><Research /></Page>} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}

export function App({ client = makeQueryClient() }: { client?: QueryClient }) {
  return (
    <QueryClientProvider client={client}>
      <SessionProvider>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </SessionProvider>
    </QueryClientProvider>
  );
}
