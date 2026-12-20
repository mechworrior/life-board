import { Dumbbell } from "lucide-react";
import { lazy } from "react";
import { pullLog } from "./api";
import { Tile } from "./Tile";

// Plain object shaped like the shell's WebPlugin (no shell import: avoids a cycle).
export default {
  id: "fitness",
  icon: Dumbbell,
  surface: "both" as const,
  Tile,
  Page: lazy(() => import("./Page")),
  quickActions: [
    {
      id: "log-workout",
      label: "Log workout",
      icon: Dumbbell,
      Sheet: lazy(() => import("./LogWorkoutSheet")),
      worksOffline: true,
    },
  ],
  offlineWrites: true,
  pullOffline: pullLog,
};
