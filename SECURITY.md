# Security policy

## Reporting a vulnerability

Report vulnerabilities privately with GitHub's **Report a vulnerability** feature (private
vulnerability reporting) on this repository. Open the Security tab and choose
"Report a vulnerability".

Do not report vulnerabilities in public issues, pull requests or discussions. Do not
include exploit details in any public place until we have agreed on a fix and a disclosure
date.

We aim to acknowledge a report within 7 days.

## Scope

In scope:

- The Android app in `app/`, including the local database and key handling.
- The server in `server/`, including authentication, authorization, the API in
  `contract/openapi.yaml`, file upload and realtime connections.
- The contract and build tooling in this repository, where they could leak data or
  credentials.

Out of scope: third-party services, and vulnerabilities in dependencies that are already
reported upstream (please report those upstream, and tell us if a fix is needed here).

Do not test against instances you do not own or operate. Do not access other users' data.

## Supported versions

Only the latest release receives security fixes. Before the first release, only the main
branch is supported.
