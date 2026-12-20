# Ledha

Ledha is accounting, billing and inventory software for Indian small businesses:
kirana shops, traders and small distributors. It covers GST invoicing, purchases,
stock, payments, a double-entry ledger and the reports a business owner and their
accountant need.

## Status

Ledha is in **early development**. It is not ready for real business use yet, and
the APIs, data model and screens will change.

## Stack

- **Backend:** Django + Django REST Framework, PostgreSQL, Celery + Redis
- **Web:** React + Vite
- **Mobile:** Expo (React Native), Android first
- **Desktop:** Electron (wraps the web app)
- **Monorepo:** pnpm workspaces for the JavaScript side

## License

Ledha is licensed under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0).
