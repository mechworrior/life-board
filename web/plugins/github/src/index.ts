import { GitPullRequest } from "lucide-react";
import { lazy } from "react";
import { Tile } from "./Tile";

// Plain object shaped like the shell's WebPlugin (no shell import: avoids a cycle).
export default {
  id: "github",
  icon: GitPullRequest,
  surface: "both" as const,
  Tile,
  Page: lazy(() => import("./Page")), // one column, so the phone uses it too
  offlineWrites: true, // it has no writes, so none needs a connection
};
