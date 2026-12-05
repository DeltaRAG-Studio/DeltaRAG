import { AlertTriangle, RefreshCw } from "lucide-react";
import React from "react";
import { resolveLocale, translate } from "@/i18n";
import { useWorkspaceStore } from "@/stores/workspaceStore";

interface ErrorBoundaryProps {
  children: React.ReactNode;
}

interface ErrorBoundaryState {
  error: Error | null;
}

export class ErrorBoundary extends React.Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error("[DeltaRAG ErrorBoundary]", error, info.componentStack);
  }

  handleReset = () => {
    this.setState({ error: null });
  };

  render() {
    if (!this.state.error) {
      return this.props.children;
    }

    const locale = resolveLocale(useWorkspaceStore.getState().locale);
    const t = (key: Parameters<typeof translate>[1]) => translate(locale, key);

    return (
      <div className="flex min-h-[60vh] items-center justify-center p-6 text-fg">
        <div className="w-full max-w-md space-y-4 rounded-2xl border border-hairline-strong bg-card p-6 text-center shadow-xl">
          <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-full bg-delta-danger/12 text-delta-danger">
            <AlertTriangle className="h-5 w-5" />
          </div>
          <div className="space-y-1.5">
            <h2 className="text-base font-semibold text-fg">{t("error.boundaryTitle")}</h2>
            <p className="text-xs leading-relaxed text-fg-muted">{t("error.boundaryDesc")}</p>
            <pre className="mt-2 max-h-28 overflow-auto rounded-lg border border-hairline bg-canvas p-2.5 text-left font-mono text-[11px] text-delta-danger">
              {this.state.error.message}
            </pre>
          </div>
          <div className="flex items-center justify-center gap-2 pt-1">
            <button
              type="button"
              onClick={this.handleReset}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-hairline bg-card px-3 text-xs font-medium text-fg hover:bg-elevated cursor-pointer"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              {t("common.retry")}
            </button>
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="inline-flex h-8 items-center gap-1.5 rounded-md bg-accent px-3 text-xs font-medium text-accent-fg hover:opacity-90 cursor-pointer"
            >
              {t("error.reloadPage")}
            </button>
          </div>
        </div>
      </div>
    );
  }
}
