import { useRouter } from "@tanstack/react-router";
import { type FormEvent, useRef, useState } from "react";
import { usePasskey } from "@/auth/passkey";
import { useLogin, useRegister } from "@/auth/session";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useQueue } from "@/offline/hooks";

// Only same-origin targets; control chars and whitespace are stripped by URL
// parsing, so "/\t/host" would otherwise become "//host". Dot segments can
// also collapse to "//host" ("/..//host"), so the result is checked too.
export function safeRedirect(target: string) {
  if (/[\p{Cc}\s]/u.test(target)) return "/";
  try {
    const url = new URL(target, window.location.origin);
    // blob: URLs report the inner origin, so the protocol is checked too.
    if (
      url.origin !== window.location.origin ||
      url.protocol !== window.location.protocol
    )
      return "/";
    const path = url.pathname + url.search + url.hash;
    const single = path.startsWith("/") && !/^\/[/\\]/.test(path);
    return single ? path : "/";
  } catch {
    return "/";
  }
}

export function Login({ redirect }: { redirect: string }) {
  const router = useRouter();
  const [token, setToken] = useState("");
  const supported = usePasskey().isSupported();
  const login = useLogin();
  const register = useRegister();
  const unsent = useQueue().length;
  const error = login.error ?? register.error;
  const unsupported = "This browser doesn't support passkeys.";
  const done = () => router.history.push(safeRedirect(redirect));
  // reset() detaches a pending mutate's onSuccess, so nothing that resets
  // either mutation may run while one is in flight.
  const busy = login.isPending || register.isPending;
  // `busy` is stale until the next render, so a fast double-click would start
  // two ceremonies; this ref is set synchronously.
  const inFlight = useRef(false);

  function start(ceremony: () => Promise<unknown>) {
    if (inFlight.current) return;
    inFlight.current = true;
    ceremony()
      .then(done, () => {}) // the error shows through the mutation's state
      .finally(() => {
        inFlight.current = false;
      });
  }

  function onRegister(event: FormEvent) {
    event.preventDefault();
    start(() => {
      login.reset();
      return register.mutateAsync(token.trim());
    });
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center gap-4 p-4">
      <Card>
        <CardHeader>
          <CardTitle>Sign in to Life-Board</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {unsent > 0 && (
            <p className="text-sm">
              {unsent} unsent {unsent === 1 ? "change is" : "changes are"} kept
              on this device. Sign in to send {unsent === 1 ? "it" : "them"}.
            </p>
          )}
          <Button
            disabled={!supported || busy}
            onClick={() =>
              start(() => {
                register.reset();
                return login.mutateAsync(undefined);
              })
            }
          >
            Sign in with passkey
          </Button>
          {!supported && (
            <p className="text-sm text-destructive">{unsupported}</p>
          )}
          {error && (
            <p role="alert" className="text-sm text-destructive">
              {error.message}
            </p>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>Set up a passkey</CardTitle>
        </CardHeader>
        <CardContent>
          <form className="flex flex-col gap-3" onSubmit={onRegister}>
            <Label htmlFor="setup-token">Setup token</Label>
            <Input
              id="setup-token"
              value={token}
              // Not `disabled`: that would drop focus to <body> mid-ceremony.
              readOnly={busy}
              aria-disabled={busy}
              onChange={(e) => {
                setToken(e.target.value);
                if (!busy) register.reset();
              }}
              autoComplete="off"
              placeholder="From make issue-setup-token"
            />
            <Button
              type="submit"
              variant="outline"
              disabled={!supported || busy || !token.trim()}
            >
              Set up passkey
            </Button>
          </form>
        </CardContent>
      </Card>
    </main>
  );
}
