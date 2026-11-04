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
  worksOffline: boolean; // stored now; the M4 offline queue will use it
}

export interface WebPlugin {
  id: string; // matches the ServerPlugin id
  icon: LucideIcon;
  surface: "mobile" | "desktop" | "both";
  Tile: Component;
  Page: LazyComponent;
  MobilePage?: LazyComponent;
  quickActions?: QuickAction[];
  offlineWrites?: boolean;
}
