import { createApiClient } from "@lifeboard/api-client";
import { useEffect, useState } from "react";

export function useHello() {
  const [message, setMessage] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    createApiClient(window.location.origin)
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
