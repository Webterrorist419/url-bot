# Changelog

## 2.0.0 — 2026-12-08

- Issue one personal free 3x-ui VPN subscription per Telegram account, with
  free renewal after expiry and administrator-owned duration, traffic and device limits.
- Add a Telegram Mini App with subscription status, traffic, VPN client import,
  registered devices, profile, four languages, and panel/plan administration.
- Select subscription inbounds by numeric IDs with checkboxes, independent of tags.
- Preserve users, custom links, required channel membership and broadcast queues.
- Recover uncertain provisioning without duplicate clients; preserve credentials
  and quota boundaries on retries and renewal. Validate Telegram initData on the server.
- Include Mini App assets and all Python modules in source installs, the standalone
  executable and Debian package. Provide an HTTPS reverse-proxy configuration.

## 1.5.0 — 2026-11-05

- Add Simplified Chinese (`zh`) and Persian (`fa`) to the language picker,
  user messages, subscription checks and the complete Telegram admin interface.
- Add separate descriptions and editable link labels for all four languages.
- Extend statistics, broadcast audiences, drafts, history and restart recovery
  to ZH/FA while preserving existing RU/EN data and recipient snapshots.

## 1.4.0

- Require explicit RU/EN selection after `/start` before opening the menu or
  checking subscription access.
- Add separate language-specific broadcast drafts, audience previews and history;
  preserve existing running recipient snapshots during database upgrades.
- Show unique-user statistics and broadcast audiences for RU and EN separately.
- Return to the same button settings after saving or cancelling URL/label edits.
- Add persistent default, blue, green and red link button colors in the admin menu.

## 1.3.0

- Publish the project as URL Bot under the MIT license.
- Use the `url-bot` package, command, service and dedicated system account.
- Remove the built-in repository URL; source updates use your configured origin
  or `BOT_REPO_URL`.
- Add source builds, build provenance, package checksums and GitHub workflows.
- Preserve five configurable links, RU/EN menus, statistics, subscription checks,
  persistent broadcasts and the SSH administration menu.
