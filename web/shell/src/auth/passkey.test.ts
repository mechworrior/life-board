import {
  startAuthentication,
  startRegistration,
  WebAuthnError,
} from "@simplewebauthn/browser";
import { beforeEach, expect, it, vi } from "vitest";
import { MESSAGES, passkeyError, realPasskeyClient } from "./passkey";

const lib = vi.hoisted(() => ({ supported: true }));

vi.mock("@simplewebauthn/browser", () => {
  class WebAuthnError extends Error {
    code: string;
    constructor({ message, code }: { message: string; code: string }) {
      super(message);
      this.code = code;
    }
  }
  return {
    browserSupportsWebAuthn: () => lib.supported,
    startRegistration: vi.fn(),
    startAuthentication: vi.fn(),
    WebAuthnError,
  };
});

const regOptions = { challenge: "c", rp: { name: "x" } } as never;
const reqOptions = { challenge: "c" } as never;
const response = { id: "i", clientExtensionResults: { credProps: 1 } };

beforeEach(() => {
  lib.supported = true;
  vi.mocked(startRegistration).mockReset();
  vi.mocked(startAuthentication).mockReset();
});

it("isSupported follows browserSupportsWebAuthn", () => {
  expect(realPasskeyClient.isSupported()).toBe(true);
  lib.supported = false;
  expect(realPasskeyClient.isSupported()).toBe(false);
});

it("register passes optionsJSON through and returns the response", async () => {
  vi.mocked(startRegistration).mockResolvedValue(response as never);
  await expect(realPasskeyClient.register(regOptions)).resolves.toEqual(
    response,
  );
  expect(startRegistration).toHaveBeenCalledWith({ optionsJSON: regOptions });
});

it("authenticate passes optionsJSON through and returns the response", async () => {
  vi.mocked(startAuthentication).mockResolvedValue(response as never);
  await expect(realPasskeyClient.authenticate(reqOptions)).resolves.toEqual(
    response,
  );
  expect(startAuthentication).toHaveBeenCalledWith({ optionsJSON: reqOptions });
});

const webauthn = (code: string, name = "Error") => {
  const error = new (WebAuthnError as never as new (o: object) => Error)({
    message: "m",
    code,
  });
  error.name = name;
  return error;
};
const dom = (name: string) => Object.assign(new Error("m"), { name });

it.each([
  ["NotAllowedError", dom("NotAllowedError"), MESSAGES.cancelled],
  ["AbortError", dom("AbortError"), MESSAGES.cancelled],
  [
    "ERROR_CEREMONY_ABORTED",
    webauthn("ERROR_CEREMONY_ABORTED", "AbortError"),
    MESSAGES.cancelled,
  ],
  ["InvalidStateError", dom("InvalidStateError"), MESSAGES.registered],
  [
    "ERROR_AUTHENTICATOR_PREVIOUSLY_REGISTERED",
    webauthn("ERROR_AUTHENTICATOR_PREVIOUSLY_REGISTERED", "InvalidStateError"),
    MESSAGES.registered,
  ],
  [
    "other code",
    webauthn("ERROR_INVALID_RP_ID", "SecurityError"),
    MESSAGES.generic,
  ],
  ["unknown value", "boom", MESSAGES.generic],
  ["null", null, MESSAGES.generic],
])("%s maps to a friendly message", (_label, error, message) => {
  expect(passkeyError(error).message).toBe(message);
});

it("register and authenticate reject with the friendly message", async () => {
  vi.mocked(startRegistration).mockRejectedValue(dom("NotAllowedError"));
  vi.mocked(startAuthentication).mockRejectedValue(dom("InvalidStateError"));
  await expect(realPasskeyClient.register(regOptions)).rejects.toThrow(
    MESSAGES.cancelled,
  );
  await expect(realPasskeyClient.authenticate(reqOptions)).rejects.toThrow(
    MESSAGES.registered,
  );
});
