---
name: forklift-dev
description: Develop and extend forklift itself. Use when working in the forklift repository on CLI commands, the registry schema, watch lifecycle flags, templates, adapters, or tests.
---
<!-- forklift v1 -->

# forklift-dev

Run from the repository root.

## Loop

```bash
bun test
bun bin/forklift --help
bun bin/forklift <command> --help
bun run docs:check
```

`bun test` covers unit tests and type errors. `docs:check` fails when the generated quickstart tables drift from `templates/situations.yaml`.

## Layout

| Path | Holds |
|---|---|
| `bin/forklift` | Dispatcher: command name → `HELP` + `run(argv)` |
| `lib/commands/` | One module per subcommand (`watch`, `sync`, `doctor`, …) |
| `lib/registry.ts` | Registry types, template filling, schema validation |
| `schema/registry.schema.yaml` | Authoritative shape of `.forklift/registry.yaml` |
| `templates/` | Rendered skills and command stubs |
| `adapters/tools.yaml` | Agent-tool install paths |
| `test/` | `bun:test` suites, including type-error checks |

## Command conventions

- Export `HELP: string[]` and `run(argv: string[]): Promise<void>`.
- Exit `0` on success, `1` on validation or operation failure, `2` on usage or a missing registry.
- Parse flags with the module-local `argOf`; do not add a dependency for argv parsing.
- Use `print()` from `../sync` for output so colors and stream behavior stay consistent.
- Pure decisions belong in a `lib/*.ts` module with tests; the command module owns I/O.

## Watch lifecycle

`forklift watch` has a run path (`--once`, `--daemon`, `--event`, `--fetch-only`) and a lifecycle path (`--status`, `--enable`, `--disable`, `--reset`, `--notify-test`, `--install-systemd`, `--uninstall-systemd`). See [references/watch-cli.md](references/watch-cli.md) for state files, exit codes, JSON shapes, systemd units, and gotchas.
