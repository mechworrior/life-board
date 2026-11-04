import type {
  AuthenticationCredential,
  CreationOptions,
  RegistrationCredential,
  RequestOptions,
} from "@lifeboard/api-client";
import { createContext, type ReactNode, useContext } from "react";

export interface PasskeyClient {
  isSupported(): boolean;
  register(options: CreationOptions): Promise<RegistrationCredential>;
  authenticate(options: RequestOptions): Promise<AuthenticationCredential>;
}

const unavailable = () =>
  Promise.reject(new Error("Passkeys are not available yet"));

// The real implementation will wrap @simplewebauthn/browser once approved.
export const stubPasskeyClient: PasskeyClient = {
  isSupported: () => false,
  register: unavailable,
  authenticate: unavailable,
};

const PasskeyContext = createContext<PasskeyClient>(stubPasskeyClient);

export function PasskeyProvider({
  client = stubPasskeyClient,
  children,
}: {
  client?: PasskeyClient;
  children: ReactNode;
}) {
  return <PasskeyContext value={client}>{children}</PasskeyContext>;
}

export const usePasskey = () => useContext(PasskeyContext);
