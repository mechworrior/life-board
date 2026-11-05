// UV may be a command plus arguments (`UV="python -m uv"`). Split on whitespace and run without
// a shell, so quoting is never an issue. Shared by env.ts and scripts/serve.mjs.
const [cmd, ...prefix] = (process.env.UV ?? "uv").trim().split(/\s+/);

/** Command and arguments to spawn `uv <args>`. */
export function uvCommand(args) {
  return { cmd, args: [...prefix, ...args] };
}
