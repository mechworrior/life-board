import { TriangleAlert } from "lucide-react";
import { Component, type ReactNode } from "react";

export function ErrorState() {
  return (
    <p
      role="alert"
      className="flex items-center gap-2 text-sm text-destructive"
    >
      <TriangleAlert className="size-4" />
      Summary unavailable
    </p>
  );
}

// Keeps one plugin's render error from blanking the rest of the shell.
export class PluginErrorBoundary extends Component<
  { children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? <ErrorState /> : this.props.children;
  }
}
