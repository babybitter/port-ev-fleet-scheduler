import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// jsdom has no matchMedia; Ant Design and Three.js quality tiers both probe it.
Object.defineProperty(window, "matchMedia", {
  writable: true,
  value: (query: string): MediaQueryList => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => undefined,
    removeListener: () => undefined,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    dispatchEvent: () => false,
  }),
});

if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = class ResizeObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

// The client calls the API at an address relative to the page, as a browser
// reads it. The Request of Node, which stands in for the browser's, insists on
// a whole address: here it reads a relative one against the address of the page.
const RequestOfNode = globalThis.Request;

class RequestOfThePage extends RequestOfNode {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    const address =
      input instanceof RequestOfNode ? input : new URL(String(input), window.location.href);
    super(address, init);
  }
}

Object.defineProperty(globalThis, "Request", {
  writable: true,
  configurable: true,
  value: RequestOfThePage,
});

afterEach(() => {
  cleanup();
});
