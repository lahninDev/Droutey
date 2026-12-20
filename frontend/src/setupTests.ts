import "@testing-library/jest-dom/vitest";

// jsdom lacks ResizeObserver, which Mantine's ScrollArea and some layout components need.
class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}
if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
}
