import type { Summary } from "@lifeboard/api-client";
import type { ComponentType, LazyExoticComponent } from "react";

// Renders a plugin's generated Summary.
export type Component = ComponentType<{ summary: Summary }>;
export type LazyComponent = LazyExoticComponent<ComponentType>;
export type QuickAction = { id: string; label: string; icon?: string };

export interface WebPlugin {
  id: string; // matches the ServerPlugin id
  name: string;
  icon: string;
  surface: "mobile" | "desktop" | "both";
  Tile: Component;
  Page: LazyComponent;
  MobilePage?: LazyComponent;
  quickActions?: QuickAction[];
  offlineWrites?: boolean;
}
