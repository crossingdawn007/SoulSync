# SoulSync fork maintenance

This repository (`crossingdawn007/SoulSync`) is a fork of `Nezreka/SoulSync` managed by
[forklift](.forklift/registry.yaml). `main` is the canonical integration branch:

- Fork-owned paths and conflict semantics are registered in `.forklift/registry.yaml`.
- `forklift sync` rebases `main` onto the latest upstream stable release (`origin/main`).
- `.github/workflows/fork-publish.yml` builds and publishes `ghcr.io/crossingdawn007/soulsync`
  on every push to `main` and refuses to build unless `Nezreka/SoulSync` `main` is an ancestor of
  the built commit.
- arr-stack's SoulSync chart pins the published image digest; update the digest after each
  successful fork-publish run.

## Operator loop

```bash
forklift status
forklift diff
forklift doctor
forklift sync --dry-run
forklift sync
forklift render
forklift install
forklift check
```

After adding a fork feature, update `.forklift/registry.yaml`, run `forklift render`,
`forklift install`, and `forklift doctor` before the next sync.

## Last Sync Point

- **Date:** 2026-12-30
- **Upstream base:** `1df71e49d56ab9ee495b609402631a6caae11e4b` (`Nezreka/SoulSync` `main` == tag `3.7.5`)
- **Notes:** Rebased onto release 3.7.5 (which already carries upstream PR #2903 OIDC
  admin-group promotion, so the obsolete `fix/oidc-admin-promotion` commit was dropped), added
  `cyan_dl`, moved fork image publishing from `fix/oidc-admin-groups` to `main`, and adopted
  forklift management.
