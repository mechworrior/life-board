import type { Summary } from "@lifeboard/api-client";
import type { LucideIcon } from "lucide-react";
import type { ComponentType, LazyExoticComponent } from "react";

// Renders a plugin's generated Summary.
export type Component = ComponentType<{ summary: Summary }>;
export type LazyComponent = LazyExoticComponent<ComponentType>;

export interface QuickAction {
  id: string; // referenced by AttentionItem.quick_action
  label: string;
  icon: LucideIcon;
  Sheet: LazyComponent; // the form the action opens
  // Its form is useful without a connection: it saves through sendOrQueue, or answers from the
  // plugin's offline copy. Others are disabled while offline.
  worksOffline: boolean;
}

export interface WebPlugin {
  id: string; // matches the ServerPlugin id
  icon: LucideIcon;
  surface: "mobile" | "desktop" | "both";
  Tile: Component;
  Page: LazyComponent;
  MobilePage?: LazyComponent;
  quickActions?: QuickAction[];
  // Every write this plugin offers can be queued. Without it, its page says offline that changes
  // need a connection.
  offlineWrites?: boolean;
  // Brings the plugin's offline copy up to date. The shell calls it while signed in: at startup,
  // after sending the queue, and when the connection or the user comes back.
  pullOffline?: () => Promise<void>;
}
