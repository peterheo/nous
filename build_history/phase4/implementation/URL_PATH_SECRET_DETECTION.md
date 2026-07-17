# URL-Path Secret Detection Repair

## Purpose

Close the credential-filter gap introduced when queryless public URLs became structured exceptions
to the generic whole-token entropy check. This is corrective post-M16 work and does not activate M17
or Phase 4 Part II.

## Implementation

- Added explicit `webhook_url` patterns for Slack incoming webhook URLs and Discord webhook URLs,
  including Discord's versioned API form and supported alternate hostnames.
- Retained the queryless HTTP(S), no-userinfo requirement for identifying a structured public URL.
- Scanned each URL path segment independently when it is at least 20 characters long.
- Classified a path segment as high entropy only above 4.2 bits per character.
- Left query, fragment, userinfo, malformed-URL, and generic non-URL behavior unchanged.
- Re-ran the M16 report generator so the checked-in Markdown and JSON posture records use the
  stricter detector against the current SQLite store.

## Calibration

The representative 24-character mixed-case random segment measures above 4.2 bits per character.
A 64-character lowercase hexadecimal identifier has a maximum four-bit alphabet and remains valid.
Weather.com, Python documentation, and ordinary hyphenated release paths also remain valid. Known
webhooks do not depend on entropy calibration.

## Boundary

This is deterministic filter hardening only. It adds no model call, semantic reviewer, dependency,
credential store, network authority, or Part II machinery.
