import { createApiClient } from "@lifeboard/api-client";
import { useEffect, useState } from "react";

// The dummy plugin is the scaffold template and is not registered, so the generated client has
// no path for its route and this reads it through a local type. A plugin made by `make new-plugin`
// is registered, so after `make api-client` its routes are typed: call `.GET("/api/<id>/...")`
// on the client directly, as the other plugins do, and drop this type.
type Hello = { message: string };
type Client = { GET: (path: string) => Promise<{ data?: Hello }> };

export function useHello() {
  const [message, setMessage] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    (createApiClient(window.location.origin) as unknown as Client)
      .GET("/api/dummy/hello")
      .then(({ data }) => {
        if (cancelled) return;
        if (data) setMessage(data.message);
        else setFailed(true);
      })
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
    };
  }, []);
  return { message, failed };
}
