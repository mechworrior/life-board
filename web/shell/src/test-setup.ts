import "@testing-library/jest-dom/vitest";

// jsdom lacks scrollTo; the router calls it.
window.scrollTo = () => {};
