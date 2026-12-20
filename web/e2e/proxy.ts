// Stands between the browser and the server, to take the server away, lose answers or deploy
// a new version of the app. Cookies ignore the port, so a session made on BASE_URL works here.
import http from "node:http";
import type { AddressInfo } from "node:net";
import { PORT } from "./env";

type Rule = "down" | "hang" | "lost" | number;

export interface ServerProxy {
  url: string;
  /** What happens to requests whose path starts with a key ("" is every request).
   * down: no connection; hang: the connection opens and nothing more happens; lost: the server acts on it but the answer never arrives;
   * a number: that status, without asking the server. */
  rules: Record<string, Rule>;
  /** Milliseconds before a request to /api is passed on. */
  delay: number;
  /** Serve a rebuilt app: every asset has a new name and the old names are gone. */
  updated: boolean;
  /** The path of every request that reached the server. */
  forwarded: string[];
  close(): Promise<void>;
}

const NAMES = /-([\w-]{8})\.(js|css|wasm)\b/g;
const NEW_NAMES = /-([\w-]{8})v2\.(js|css|wasm)$/;

export async function startProxy(): Promise<ServerProxy> {
  const server = http.createServer(async (req, res) => {
    let path = req.url ?? "/";
    const key = Object.keys(proxy.rules).find((prefix) =>
      path.startsWith(prefix),
    );
    const rule = key === undefined ? undefined : proxy.rules[key];
    if (rule === "down") return void req.socket.destroy();
    if (rule === "hang") return;
    if (typeof rule === "number") return void res.writeHead(rule).end();
    if (proxy.updated && path.startsWith("/assets/")) {
      if (!NEW_NAMES.test(path)) return void res.writeHead(404).end();
      path = path.replace(NEW_NAMES, "-$1.$2");
    }
    if (proxy.updated) {
      // The server's files have not really changed: don't let it say so.
      delete req.headers["if-none-match"];
      delete req.headers["if-modified-since"];
    }
    if (proxy.delay && path.startsWith("/api/"))
      await new Promise((done) => setTimeout(done, proxy.delay));
    proxy.forwarded.push(path);
    const onward = http.request(
      {
        host: "127.0.0.1",
        port: PORT,
        path,
        method: req.method,
        headers: { ...req.headers, "accept-encoding": "identity" },
      },
      async (answer) => {
        const chunks: Buffer[] = [];
        for await (const chunk of answer) chunks.push(chunk);
        if (rule === "lost") return void req.socket.destroy();
        let body: Buffer = Buffer.concat(chunks);
        const type = answer.headers["content-type"] ?? "";
        if (proxy.updated && /html|javascript|css/.test(type))
          body = Buffer.from(
            body
              .toString("utf8")
              .replace(NAMES, "-$1v2.$2")
              .replace(/const VERSION = "/, "$&v2"),
          );
        // Only what the service worker saved may help: nothing from the browser's own cache.
        const headers = { ...answer.headers, "cache-control": "no-store" };
        delete headers["content-length"];
        res.writeHead(answer.statusCode ?? 500, headers).end(body);
      },
    );
    onward.on("error", () => req.socket.destroy());
    req.pipe(onward);
  });
  await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
  const proxy: ServerProxy = {
    url: `http://localhost:${(server.address() as AddressInfo).port}`,
    rules: {},
    delay: 0,
    updated: false,
    forwarded: [],
    close: () =>
      new Promise((done) => {
        server.close(() => done());
        server.closeAllConnections();
      }),
  };
  return proxy;
}
