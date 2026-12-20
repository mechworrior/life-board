import { BookPlus, Library, SearchCheck } from "lucide-react";
import { lazy } from "react";
import { Tile } from "./Tile";

// Plain object shaped like the shell's WebPlugin (no shell import: avoids a cycle).
export default {
  id: "library",
  icon: Library,
  surface: "both" as const,
  Tile,
  Page: lazy(() => import("./Page")),
  MobilePage: lazy(() => import("./MobilePage")),
  quickActions: [
    {
      id: "add-item",
      label: "Add book",
      icon: BookPlus,
      Sheet: lazy(() => import("./AddItemSheet")),
      worksOffline: true,
    },
    {
      id: "check-owned",
      label: "Check owned",
      icon: SearchCheck,
      Sheet: lazy(() => import("./CheckOwnedSheet")),
      worksOffline: true,
    },
  ],
  offlineWrites: true,
  pullOffline: async () => (await import("./offline")).pullItems(),
};
