import { Utensils, UtensilsCrossed } from "lucide-react";
import { lazy } from "react";
import { pullLog } from "./api";
import { Tile } from "./Tile";

// Plain object shaped like the shell's WebPlugin (no shell import: avoids a cycle).
export default {
  id: "food",
  icon: UtensilsCrossed,
  surface: "both" as const,
  Tile,
  Page: lazy(() => import("./Page")),
  quickActions: [
    {
      id: "log-meal",
      label: "Log meal",
      icon: Utensils,
      Sheet: lazy(() => import("./LogMealSheet")),
      worksOffline: true,
    },
  ],
  offlineWrites: true,
  pullOffline: pullLog,
};
