import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createRouter,
  type RouterHistory,
  RouterProvider,
} from "@tanstack/react-router";
import { type PasskeyClient, PasskeyProvider } from "./auth/passkey";
import { watchSession } from "./auth/session";
import { installUnauthorizedHandler } from "./auth/unauthorized";
import type { WebPlugin } from "./plugin";
import { PluginsProvider } from "./plugins-context";
import { routeTree } from "./routeTree.gen";

const createAppRouter = (queryClient: QueryClient, history?: RouterHistory) =>
  createRouter({ routeTree, context: { queryClient }, history });

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof createAppRouter>;
  }
}

// The app's bootstrap, shared by main.tsx and the tests.
export function setupApp({
  queryClient = new QueryClient(),
  history,
}: {
  queryClient?: QueryClient;
  history?: RouterHistory;
} = {}) {
  const router = createAppRouter(queryClient, history);
  const stopUnauthorized = installUnauthorizedHandler(router, queryClient);
  const stopWatching = watchSession(queryClient);
  const cleanup = () => {
    stopUnauthorized();
    stopWatching();
  };
  return { router, queryClient, cleanup };
}

export type AppSetup = ReturnType<typeof setupApp>;

export function App({
  app,
  passkey,
  plugins,
}: {
  app: AppSetup;
  passkey?: PasskeyClient;
  plugins?: WebPlugin[];
}) {
  return (
    <QueryClientProvider client={app.queryClient}>
      <PasskeyProvider client={passkey}>
        <PluginsProvider plugins={plugins}>
          <RouterProvider router={app.router} />
        </PluginsProvider>
      </PasskeyProvider>
    </QueryClientProvider>
  );
}
