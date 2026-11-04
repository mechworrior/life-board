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

// A rejected React.lazy import stays rejected, so retrying cannot recover it.
function isChunkError(error: unknown) {
  const text = error instanceof Error ? `${error.name} ${error.message}` : "";
  return /ChunkLoadError|dynamically imported module|Loading chunk|Importing a module script/i.test(
    text,
  );
}

interface Props {
  message: string;
  children: ReactNode;
}

// Keeps one plugin's render error from blanking the rest of the shell.
export class PluginErrorBoundary extends Component<
  Props,
  { error: unknown; failed: boolean }
> {
  state = { error: null as unknown, failed: false };

  static getDerivedStateFromError(error: unknown) {
    return { error, failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    const chunk = isChunkError(this.state.error);
    return (
      <ErrorState message={this.props.message}>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={(e) => {
            // Tiles sit inside a Link; don't navigate.
            e.preventDefault();
            if (chunk) window.location.reload();
            else this.setState({ error: null, failed: false });
          }}
        >
          {chunk ? "Reload" : "Retry"}
        </Button>
      </ErrorState>
    );
  }
}
