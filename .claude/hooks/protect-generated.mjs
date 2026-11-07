// PreToolUse hook: web/api-client/{openapi.json,src/schema.d.ts} are generated, never hand-edited.
import path from "node:path";

// Matched as a suffix of the absolute path, so a worktree's copies count too.
const GENERATED = ["/web/api-client/openapi.json", "/web/api-client/src/schema.d.ts"];

let raw = "";
for await (const chunk of process.stdin) raw += chunk;

let input = {};
try {
  input = JSON.parse(raw);
} catch {
  process.exit(0); // not ours to block on bad input
}

const file = input.tool_input?.file_path ?? input.tool_input?.notebook_path;
if (typeof file === "string") {
  const root = process.env.CLAUDE_PROJECT_DIR || input.cwd || process.cwd();
  const norm = (p) => path.resolve(root, p.replaceAll("\\", "/")).replaceAll("\\", "/");
  // Windows paths are case-insensitive.
  const fold = (p) => (process.platform === "win32" ? p.toLowerCase() : p);
  const target = fold(norm(file));
  if (GENERATED.some((g) => target.endsWith(fold(g)))) {
    console.error("generated file: run make api-client");
    process.exit(2);
  }
}
process.exit(0);
