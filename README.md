# Open Dong (دونگینو)

Open Dong is an open-source app and a self-hostable server for splitting the costs of
friend gatherings (دورهمی) and trips. A group keeps one shared ledger, the app computes each
person's share per event with weights (for example, a child counts as half an adult), and it
suggests the fewest transfers that settle everyone's balance.

**Status: early development, not usable yet.** Nothing here is released. The product spec and
the epic plan are in progress.

## Layout

| Path | Contents |
| --- | --- |
| `app/` | Android app (Flutter): themed shell, features from epic E1 onward |
| `server/` | Server (FastAPI, Postgres): skeleton with row-level security, features from epic E1 onward |
| `contract/` | `openapi.yaml`, the single source of the HTTP API |
| `docs/` | Product spec, epic plan, architecture decisions and threat model |
| `tool/` | Scripts that mirror the CI checks locally, and git hooks |

## Documents

- [Product spec and epic plan](docs/epic-plan.md)
- [Contributing](CONTRIBUTING.md)
- [Security policy](SECURITY.md)
- [Code of conduct](CODE_OF_CONDUCT.md)

## Licence

Copyright (C) the Open Dong contributors.

The code in this repository is licensed under the GNU Affero General Public License v3.0 or
any later version (AGPL-3.0-or-later). See [LICENSE](LICENSE).
