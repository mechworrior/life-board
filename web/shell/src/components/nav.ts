import { Home, LayoutGrid, RefreshCw, Settings } from "lucide-react";

export const navItems = [
  { to: "/", label: "Home", icon: Home, exact: true },
  { to: "/apps", label: "Apps", icon: LayoutGrid, exact: false },
  { to: "/sync", label: "Sync", icon: RefreshCw, exact: false },
  { to: "/settings", label: "Settings", icon: Settings, exact: false },
] as const;
