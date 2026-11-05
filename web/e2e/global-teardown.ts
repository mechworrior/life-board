import { removeDataDir } from "./env";

// The webServer may still be stopping and hold the database; removal is best effort.
export default function globalTeardown() {
  removeDataDir();
}
