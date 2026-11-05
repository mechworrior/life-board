import type {
  AuthenticationCredential,
  CreationOptions,
  RegistrationCredential,
  RequestOptions,
} from "@lifeboard/api-client";
import {
  browserSupportsWebAuthn,
  startAuthentication,
  startRegistration,
  WebAuthnError,
} from "@simplewebauthn/browser";
import { createContext, type ReactNode, useContext } from "react";

export interface PasskeyClient {
  isSupported(): boolean;
  register(options: CreationOptions): Promise<RegistrationCredential>;
  authenticate(options: RequestOptions): Promise<AuthenticationCredential>;
}

export const MESSAGES = {
  cancelled: "Passkey request was cancelled or timed out.",
  registered: "This passkey is already registered.",
  unsupported: "This browser doesn't support passkeys.",
  generic: "Passkey request failed. Please try again.",
};

// Maps the library's WebAuthnError codes and raw DOMExceptions to friendly text.
export function passkeyError(error: unknown): Error {
  const name = (error as { name?: unknown } | null)?.name;
  const code = error instanceof WebAuthnError ? error.code : undefined;
  if (
    code === "ERROR_AUTHENTICATOR_PREVIOUSLY_REGISTERED" ||
    name === "InvalidStateError"
  )
    return new Error(MESSAGES.registered);
  if (
    code === "ERROR_CEREMONY_ABORTED" ||
    name === "NotAllowedError" ||
    name === "AbortError"
  )
    return new Error(MESSAGES.cancelled);
  return new Error(MESSAGES.generic);
}

async function friendly<T>(run: () => Promise<T>): Promise<T> {
  try {
    return await run();
  } catch (error) {
    throw passkeyError(error);
  }
}

// The library types clientExtensionResults as an interface (no index
// signature); ours is { [key: string]: unknown }. A spread copy is assignable.
const extensions = (results: object): { [key: string]: unknown } => ({
  ...results,
});

export const realPasskeyClient: PasskeyClient = {
  isSupported: () => browserSupportsWebAuthn(),
  register: (optionsJSON) =>
    friendly(async () => {
      const credential = await startRegistration({ optionsJSON });
      return {
        ...credential,
        clientExtensionResults: extensions(credential.clientExtensionResults),
      };
    }),
  authenticate: (optionsJSON) =>
    friendly(async () => {
      const credential = await startAuthentication({ optionsJSON });
      return {
        ...credential,
        clientExtensionResults: extensions(credential.clientExtensionResults),
      };
    }),
};

const PasskeyContext = createContext<PasskeyClient>(realPasskeyClient);

export function PasskeyProvider({
  client = realPasskeyClient,
  children,
}: {
  client?: PasskeyClient;
  children: ReactNode;
}) {
  return <PasskeyContext value={client}>{children}</PasskeyContext>;
}

export const usePasskey = () => useContext(PasskeyContext);
