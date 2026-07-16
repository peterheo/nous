# M13 Implementation: Egress, Credentials, and Disclosure Schema

## Purpose

M13 establishes the only authorized boundary for external I/O. External access is disabled by
default, host authority is fixed at process startup, credentials are fetched only inside the gateway,
and every external action has a durable disclosure record before network execution.

## Implementation

- Migration `0003_external.sql` adds `external_calls`, binds one row to each action, adds the action
  disclosure hash, and rebuilds `checkpoints` to admit `waiting_for_external_condition`.
- `EgressSettings` defaults to disabled with no allowed hosts; `CredentialSettings` defaults to the
  `nous-harness` Keychain prefix.
- `EgressExecutor` requires HTTPS, exact membership in both the process allowlist and tool-declared
  hosts, public address resolution, and no redirects. Every denial emits `egress_denied`.
- `KeychainCredentials` invokes `/usr/bin/security` at execution time and emits only the service name.
- Registry enums now admit `external` and `always`; external registrations require provider, hosts,
  and outbound data categories, and fail if a declared host is not configured.
- Confirmations bind the argument hash and immutable disclosure hash. `GET /task/{id}` exposes the
  original `external_calls` rows used by the terminal confirmation renderer.

## Safety Boundaries

The gateway scans every tool result with the shared secrets detector before returning an observation.
It never records arguments, headers, credential values, response bodies, or exception text in tool
events. Allowlist changes require restart and no wildcard or hot-reload path exists.

## Definition of Done

The M13 suite proves disabled-egress denial, HTTPS/exact-host rules, subdomain and redirect denial,
private-address rejection, registration-time disclosure checks, migration support, and a full-store
credential non-disclosure scan.
