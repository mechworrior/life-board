import "@testing-library/jest-dom/vitest";
import { beforeEach } from "vitest";

beforeEach(() => localStorage.clear()); // what the app remembers between visits

// jsdom lacks scrollTo; the router calls it.
window.scrollTo = () => {};

// jsdom lacks matchMedia; default to the phone layout (no query matches).
Object.defineProperty(window, "matchMedia", {
  configurable: true,
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }),
});
