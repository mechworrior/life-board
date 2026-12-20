// Small answers the shell needs to open without a connection: the session, the apps and the
// tiles. In localStorage, so they are there before the first render; sign-out forgets them.
const PREFIX = "lifeboard.remembered.";

export function remember(key: string, value: unknown) {
  try {
    localStorage.setItem(PREFIX + key, JSON.stringify(value));
  } catch {
    // storage full or unavailable: the app just won't open offline
  }
}

export function remembered<T>(key: string): T | undefined {
  try {
    return JSON.parse(localStorage.getItem(PREFIX + key) ?? "") as T;
  } catch {
    return undefined;
  }
}

export function forgetAll() {
  try {
    for (const key of Object.keys(localStorage))
      if (key.startsWith(PREFIX)) localStorage.removeItem(key);
  } catch {
    // storage unavailable: nothing was remembered
  }
}
