// Small parts that plugins which log things by day share (Food, Fitness).
import { useEffect, useRef, useState } from "react";
import { deviceOffset, offsetText } from "./days";

export const inputCls =
  "w-full rounded-md border bg-background px-3 py-2 text-sm disabled:opacity-50";
export const primaryBtn =
  "rounded-md bg-neutral-900 px-4 py-2 text-sm text-white disabled:opacity-50";
export const secondaryBtn =
  "rounded-md border px-4 py-2 text-sm disabled:opacity-50";
export const listCls = "divide-y overflow-hidden rounded-lg border";

const TICK_MS = 30_000;

/** The time, kept up to date, so an open page moves on to the next day. */
export function useNow(): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const tick = () => setNow(new Date());
    const timer = setInterval(tick, TICK_MS);
    document.addEventListener("visibilitychange", tick); // timers sleep in a hidden app
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, []);
  return now;
}

export function Problem({ children }: { children: React.ReactNode }) {
  return (
    <p role="alert" className="text-sm text-red-700">
      {children}
    </p>
  );
}

/** For an element (tabIndex -1) that replaces the one that had the focus. */
export function useFocusOnMount<E extends HTMLElement>(wanted = true) {
  const ref = useRef<E>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: only when it appears
  useEffect(() => {
    if (wanted) ref.current?.focus();
  }, []);
  return ref;
}

export function Done({ children }: { children: React.ReactNode }) {
  const ref = useFocusOnMount<HTMLParagraphElement>();
  return (
    <p ref={ref} role="status" tabIndex={-1} className="text-base outline-none">
      {children}
    </p>
  );
}

export function UnsentChip({ row }: { row: { unsent?: string } }) {
  if (!row.unsent || row.unsent === "sending") return null;
  return (
    <span className="shrink-0 rounded-full border border-amber-500 px-2 py-0.5 text-xs">
      {row.unsent === "waiting" ? "Waiting to send" : "Not saved"}
    </span>
  );
}

function ago(iso: string): string {
  const minutes = Math.floor((Date.now() - Date.parse(iso)) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  return hours < 48 ? `${hours} h ago` : `${Math.floor(hours / 24)} days ago`;
}

/** Where an offline answer comes from, or nothing for the server's. */
export function CopyNote({ offline }: { offline?: { copiedAt?: string } }) {
  if (!offline) return null;
  return (
    <p className="text-sm">
      {offline.copiedAt
        ? `From the copy on this device, last updated ${ago(offline.copiedAt)}.`
        : "The server can't be reached, and this device has no copy yet."}
    </p>
  );
}

/** Shown while this device's clock is not the one the reminder goes by. It never switches by
 * itself: a phone abroad and a PC at home would keep changing it back. */
export function OffsetNotice({
  stored,
  disabled,
  problem,
  onUse,
}: {
  stored?: number; // minutes from UTC; unset: there are no settings yet
  disabled: boolean;
  problem?: string;
  onUse: (device: number) => void;
}) {
  const device = deviceOffset();
  if (stored === undefined || stored === device) return null;
  return (
    <div className="space-y-2 rounded-lg border border-amber-500 p-3 text-sm">
      <p>
        Reminders use {offsetText(stored)}, this device is on{" "}
        {offsetText(device)}.
      </p>
      <button
        type="button"
        className={secondaryBtn}
        disabled={disabled}
        onClick={() => onUse(device)}
      >
        Use this device's time
      </button>
      {problem && <Problem>{problem}</Problem>}
    </div>
  );
}
