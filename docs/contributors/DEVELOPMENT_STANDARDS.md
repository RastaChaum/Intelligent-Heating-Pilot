# Development Standards

This document is the quick-reference source of truth for day-to-day development standards.
For full architectural rules, see [../../.github/copilot-instructions.md](../../.github/copilot-instructions.md).

## Core Engineering Rules

- Keep domain code free of `homeassistant.*` imports.
- Use complete type hints on all public functions and methods.
- Add Google-style docstrings to public classes and methods.
- Keep business logic in domain and translation logic in infrastructure.
- Use Poetry for all Python commands and dependency management.

## Documentation Layout

- User-facing and contributor-facing documentation belongs in `docs/`.
- The repository root should only contain standard GitHub entry documents such as `README.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, and `LICENSE`.
- Do not add ad-hoc reports, delivery summaries, implementation notes, or versioned release-note markdown files at the repository root.
- Put architecture references in `docs/architecture/` and maintainer procedures in `docs/maintainers/`.
- Summaries of completed work belong in pull requests, GitHub Releases, or chat responses, not in new repository markdown files.

## Logging

| Level | Use for |
| --- | --- |
| `DEBUG` | Method entry and exit, parameters, return values, initialization |
| `INFO` | Device state changes, business results, actions actually performed |
| `WARNING` | Recoverable problems and degraded behavior |
| `ERROR` | Unrecoverable failures |

Infrastructure logs that mention an IHP device must use the Home Assistant `friendly_name` instead of the raw entity ID.

## Adding a Setting

Every configurable setting is declared once, in the domain catalog (`domain/services/settings_catalog.py`):

1. Add its key and built-in default to `domain/constants.py` (`const.py` re-exports them; the domain never imports `const.py`).
2. Add a `SettingDefinition` to the catalog with its theme, its scope (`SHAREABLE` can be inherited from the central configuration, `DEVICE` never is) and whether "none" is a valid value (`optional`).
3. Map the key to a selector in `config_flow_selectors.py` (bounds and unit for a number).
4. Add its label and help text to `strings.json`, `translations/en.json` and `translations/fr.json`: in the theme step (every setting of the theme; a shareable one is shown there with its **Inherited / Custom** toggle) and, for a shareable setting, in the `central_<theme>` step too. The translation parity tests walk the catalog and fail on a missing text.
5. Read it in `HADeviceConfigReader` from the resolved settings, never from the entry directly.

A device-only setting is never read from the central values, even if they hold the key.

## Testing

- Use BDD for business-visible behavior.
- Use unit tests for edge cases, failures, and algorithmic logic.
- Add regression tests for every production bug that escaped existing coverage.
- Prefer centralized fixtures and fast domain tests.

## Changelog

`CHANGELOG.md` says at a glance what a release brings. The details stay in the issues and
pull requests.

- **One entry per issue** (per pull request when there is no issue), whatever the number of
  pull requests, commits or fixes behind it. A later change for the same unreleased issue
  rewrites its entry instead of adding one.
- **One short sentence**, about 150 characters after the title: what the user gains or what
  no longer happens. No root cause, mechanism, internal name, command or measurement.
- **One category** per entry (`Added`, `Changed`, `Fixed`, `Removed`): the one that matters
  most to the user. A bug fix that ships with a recovery action goes under `Fixed`.
- **Format:** `- **Title** (#123) – Sentence.`
- **Only when needed:** a second short sentence if the user has to act (breaking change,
  manual step), and `Thanks to @login for …` to credit a contributor.
- Changes users cannot notice (CI, refactoring, tests, dependencies) have no entry, unless
  the pull request checks require one.

```markdown
### Fixed

- **No more lost heating cycles** (#352) – A failed reading is retried, and the card can learn again from the history without losing older cycles.
```

## Pull Request Checklist

- Domain boundaries are respected.
- New or changed public APIs are typed and documented.
- Tests cover the modified behavior.
- Documentation is updated when user-visible or contributor-visible behavior changed.
- New markdown files were added only when they belong in the permanent docs structure.

## References

- [CONTRIBUTING.md](./CONTRIBUTING.md)
- [WORKFLOW_MODEL.md](./WORKFLOW_MODEL.md)
- [../architecture/OVERVIEW.md](../architecture/OVERVIEW.md)
- [../maintainers/RELEASE_PROCESS.md](../maintainers/RELEASE_PROCESS.md)
- [../../.github/copilot-instructions.md](../../.github/copilot-instructions.md)
