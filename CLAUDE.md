# CLAUDE.md

This project's agent instructions live in [AGENTS.md](AGENTS.md). Read and follow
them.

@AGENTS.md

Key reminders for this repo:

- Run the full quality gate before committing (see AGENTS.md): ruff,
  ruff-format, codespell, deptry, interrogate, mypy, ty, pytest (pytest also
  checks the version agrees across pyproject, CITATION and the README).
- Branch, open a PR, squash-merge when CI is green.
- Commit as the repository owner.
- Tests never hit the SNB data portal: stub HTTP with `responses`, serving the
  fixtures in `tests/fixtures` (portal-shaped, synthetic numbers). The one live
  smoke test is deselected by default.
- The portal needs no key. Never commit secrets; any future credential comes
  from an environment variable.
- Releases bump the version in `pyproject.toml`, `CITATION.cff`,
  `src/snb/__init__.py`, the README citation and `uv.lock` together.
- Citation and data terms: keep `CITATION.cff`, the README citation and the
  README "Data and terms" section up to date; SNB data are for non-commercial
  use with the SNB named as the source. Do not commit real SNB numbers as
  fixtures.
