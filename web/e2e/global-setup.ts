import { issueSetupToken } from "./env";

// Runs after the webServer is up (and the database migrated). Tests read the token from env;
// workers inherit it.
export default function globalSetup() {
  process.env.LIFEBOARD_E2E_SETUP_TOKEN = issueSetupToken();
}
