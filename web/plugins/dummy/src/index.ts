import { BellRing, Smile } from "lucide-react";
import { lazy } from "react";
import { Tile } from "./Tile";

// Plain object shaped like the shell's WebPlugin (no shell import: avoids a cycle).
export default {
  id: "dummy",
  icon: Smile,
  surface: "both" as const,
  Tile,
  Page: lazy(() => import("./Page")),
  MobilePage: lazy(() => import("./MobilePage")),
  quickActions: [
    {
      id: "ping",
      label: "Send ping",
      icon: BellRing,
      Sheet: lazy(() => import("./PingSheet")),
      worksOffline: true,
    },
  ],
  offlineWrites: false, // the ping form only pretends to send
};
