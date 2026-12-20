import { createFileRoute } from "@tanstack/react-router";
import { Sync } from "@/screens/sync";

export const Route = createFileRoute("/sync")({ component: Sync });
