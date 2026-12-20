import type { GithubOverview } from "@lifeboard/api-client";

export function timeAgo(iso: string): string {
  const minutes = Math.floor((Date.now() - Date.parse(iso)) / 60_000);
  const [n, unit] =
    minutes < 60
      ? [minutes, "minute"]
      : minutes < 24 * 60
        ? [Math.floor(minutes / 60), "hour"]
        : [Math.floor(minutes / (24 * 60)), "day"];
  return n < 1 ? "just now" : `${n} ${unit}${n === 1 ? "" : "s"} ago`;
}

type ErrorKind = NonNullable<GithubOverview["error"]>;

// What went wrong, and what to do about it.
export const ERRORS: Record<ErrorKind, [problem: string, advice: string]> = {
  token_rejected: [
    "GitHub refused the token.",
    "It may be wrong, expired or revoked. Set a new GITHUB_TOKEN on the server and restart it.",
  ],
  forbidden: [
    "The GitHub token lacks a permission.",
    "docs/OPERATIONS.md lists the ones it needs.",
  ],
  rate_limited: [
    "GitHub asked us to wait.",
    "The server tries again once the wait is over.",
  ],
  unreachable: [
    "GitHub could not be reached.",
    "The server tries again every 10 minutes.",
  ],
  unexpected: [
    "GitHub gave an answer this app does not understand.",
    "The server tries again every 10 minutes.",
  ],
};
