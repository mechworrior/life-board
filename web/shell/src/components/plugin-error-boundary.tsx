import { TriangleAlert } from "lucide-react";
import { Component, type ReactNode } from "react";
import { Button } from "@/components/ui/button";

export function ErrorState({
  message = "Summary unavailable",
  children,
}: {
  message?: string;
  children?: ReactNode;
}) {
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center gap-2 text-sm text-destructive"
    >
      <TriangleAlert className="size-4" />
      {message}
      {children}
    </div>
  );
}

interface Props {
  message: string;
  // React.lazy caches a rejected import and the shell can't re-call the
  // loader, so lazy surfaces can only Reload; non-lazy ones can Retry.
  lazy?: boolean;
  children: ReactNode;
}

// Keeps one plugin's render error from blanking the rest of the shell.
export class PluginErrorBoundary extends Component<Props, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    const { lazy = false } = this.props;
    return (
      <ErrorState message={this.props.message}>
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="relative z-10"
          onClick={() => {
            if (lazy) window.location.reload();
            else this.setState({ failed: false });
          }}
        >
          {lazy ? "Reload" : "Retry"}
        </Button>
      </ErrorState>
    );
  }
}
