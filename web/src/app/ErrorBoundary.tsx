import { Component, type ErrorInfo, type ReactNode } from "react";

type Props = {
  children: ReactNode;
  /** What is shown instead when a child fails to render; `reset` lets the child try again. */
  fallback: (error: unknown, reset: () => void) => ReactNode;
};

type State = { error: unknown | null };

/** Keeps a failure of one part of the page from taking the whole page down. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: unknown): State {
    return { error };
  }

  componentDidCatch(error: unknown, info: ErrorInfo): void {
    // The browser console keeps the traceback; the page shows only words.
    console.error("A part of the page failed to render", error, info.componentStack);
  }

  render(): ReactNode {
    const { error } = this.state;
    if (error === null) {
      return this.props.children;
    }
    return this.props.fallback(error, () => this.setState({ error: null }));
  }
}
