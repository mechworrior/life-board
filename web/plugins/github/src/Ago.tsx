import { useEffect, useState } from "react";
import { timeAgo } from "./lib";

// Polls that bring the same data render nothing, so the age keeps its own clock.
const TICK_MS = 30_000;

export function Ago({ iso }: { iso: string }) {
  const [, tick] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => tick((n) => n + 1), TICK_MS);
    return () => clearInterval(timer);
  }, []);
  return timeAgo(iso);
}
