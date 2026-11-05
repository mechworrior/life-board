# 0010. Passkey format limits

- Status: accepted
- Date: 2026-11-05
- Enforced by: `api/tests/test_webauthn_contract.py` (one contract for the real verifier and the fake), `api/tests/test_webauthn_real.py`
- Source: `api/lifeboard/core/webauthn.py` docstring; commits `a848d45`, `1d2412f`, `77764a7`, `b8d6893`; PR #2 body (contract suite).

## Context
- The real verifier is `py_webauthn` 3.0.1 behind `WebAuthnVerifier` (`a848d45`). The library parses more than it checks; the gaps are listed in the `api/lifeboard/core/webauthn.py` docstring.
- An `android-safetynet` statement made the library raise `AttributeError`, which escaped as a 500 (`1d2412f`).
- The library parses `crossOrigin` but never checks it (`77764a7`).
- "none" attestation signs nothing, so the library accepts a key that can never verify a login; a reset token plus one such key would replace every working passkey (`b8d6893`).

## Decision
- Only "none" and "packed" attestation are accepted (we ask for "none"); other formats are refused before the library runs.
- A ceremony with `crossOrigin` set is rejected.
- Registration requires a key suited to its alg (ES256 on P-256, RS256 with at least 2048 bits) and caps the credential id at 1023 bytes; login refuses a longer id before any lookup.
- The adapter compares `userHandle` itself and rejects a missing one.
- Every failure, including an exception the library lets escape, becomes `WebAuthnError`, which the routes answer with 401.

## Rejected
- Trusting `py_webauthn` alone: the cases above are not covered by it.

## Consequences
- Some authenticators that only send other attestation formats cannot register.
- A new rule must be added to the contract suite so the fake and the real verifier stay equal.
