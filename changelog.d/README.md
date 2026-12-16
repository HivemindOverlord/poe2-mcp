# Changelog fragments

Do not edit `CHANGELOG.md` in a pull request. Add one new file here instead,
named after the PR number: `changelog.d/<PR number>.md` (use the branch name
until the PR has a number). Each PR owns its own file, so two open PRs can never
conflict over the changelog.

A fragment uses the same format as `CHANGELOG.md`: category headers, then
line items.

```
--- MCP Tools ---
* Add `pob_attribute_damage`: measures what each part of a build is worth (#248)

--- Bug Fixes ---
* Fix `inspect_spell_gem` returning `Error: 0` for Doom Blast (#246)
```

Categories, in order: BREAKING CHANGES, MCP Tools, Calculators, API, Database,
Knowledge, Infrastructure, Bug Fixes, Deprecated. Categories already used in
`CHANGELOG.md` (Docker, Licensing...) are accepted too.

When a release is cut, fold the fragments into the `## Unreleased` section of
`CHANGELOG.md` and delete them:

```
python scripts/build_changelog_v1.py --dry-run   # preview
python scripts/build_changelog_v1.py             # fold and delete
```

CI runs `python scripts/build_changelog_v1.py --check` to validate fragments.
