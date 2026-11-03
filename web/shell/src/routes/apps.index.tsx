import { createFileRoute } from "@tanstack/react-router";
import { AppsList } from "@/screens/apps";

export const Route = createFileRoute("/apps/")({ component: AppsList });
