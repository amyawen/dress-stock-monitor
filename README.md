# Read-only dress stock monitor

A generic Playwright storefront stock monitor. It selects the requested size, cup and length only where present, checks visible stock button state, and never adds items to a bag or purchases anything.

## Configuration
Set repository Actions secrets `WATCH_CONFIG` and `NTFY_TOPIC`. The former must be a JSON object with a Fernet key (`state_key`) and `items`, a list of rows `[product ID or URL slug, size, cup preference, length preference]`. Cup and length preferences may be `any`, or the desired specific option. For length, `regular_if_offered` selects regular length when a length selector exists, and checks the standard length when no selector exists. Never commit actual configuration, private wishlist, or plaintext state. No user-specific details are printed in public logs. The workflow caches only authenticated encrypted state; cache eviction can cause a repeated alert on a subsequent first-seen available variant.

Manual workflow modes are diagnostic, alert, and notification. The recurring workflow runs every ten minutes; alerts are sent on first confirmed availability or a verified restock. Public repository scheduled workflows may be disabled following prolonged repository inactivity; review the Actions history periodically. GitHub scheduled runs can be delayed or skipped. Stock observations are snapshots and do not guarantee successful purchase.

The ntfy topic acts like a shared secret on a public server; select a long random topic and keep it confidential.
