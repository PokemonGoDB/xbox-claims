# Xbox translation claims

This is an initial catalog. Translation research is ongoing. An empty patch list does not establish that a game is untranslated.

Check [titles.json](titles.json) for listed games and [claims.json](claims.json) for active projects.
Open an issue for missing games, corrections or third-party patch reports.

## In progress

<!-- board:start -->
_No active claims._

Of the 47 games on the list: 36 have no English patch recorded, 3 only an unfinished one, 6 a complete English patch, and 2 are already in English.
<!-- board:end -->

## Using it

Python 3.8 or newer works without extra packages. Download the standalone script in a folder for this system.

```bash
curl -fsSLO https://raw.githubusercontent.com/PokemonGoDB/xbox-claims/main/claim.py
python3 claim.py list
python3 claim.py open
```

Once a title is listed, use its exact name with `check`, then `claim` if available.
Repeat `claim` with `--status paused` or `--note "Testing"` to update it.
Use `done` when leaving a project or `release` with `--version` and `--url` when publishing.
Use `--help` for details.

## Contributor pilot

Reading is public. [Apply for access](https://github.com/PokemonGoDB/xbox-claims/issues/new?template=access.yml)
to manage your own projects. No repository write access is needed.
Update your copy once with the download above or `git pull --ff-only` in a clean clone.
Sign in with `gh auth login` or use a token with Issues read and write permission.

Writes open **public GitHub issues**. Keep private details out of notes. The bot processes only the
original body. Editing or reopening a request will not apply it again. The CLI prints a link and waits
up to about two minutes. Check that link before retrying.
A preview that would require review closes automatically. Submit without `--dry-run` to request review.
Exit codes are 0 for accepted, 1 for taken,
3 for review, 70 for errors or rejection and 75 for pending. Try a preview without publishing changes:

```bash
python3 claim.py --dry-run claim "Angelic Concert"
```

- Claim, refresh, pause and drop your own projects. Use plain text notes. Shared claims
  (`--anyway`), links in notes and more than ten current claims by default need review.
- For automatic English releases, hold the English claim or update your own existing credit.
  Use a published GitHub release tag URL from an approved repository. The version must
  match the end of the tag or the release title. For example, a title ending in
  `English v0.9.1` accepts `--version 0.9.1` even if the tag still ends in `_0.9`.
  Use `--by` only for registered credits. Partial releases
  also remove your claim, so claim again if work continues.
- For other sources or exceptions, a maintainer reviews the open issue. Without the CLI,
  open a regular issue describing your project or correction.

### Maintainers

Verify the application author and repository ownership. Use `gh api users/LOGIN --jq .id`
and `gh api repos/OWNER/REPO --jq .id` to obtain numeric IDs. Add the account to
[contributors.json](contributors.json) with a stable `who`, unique alternative `credits`
and exact release repository names mapped to IDs. Keep names unique ignoring case.
Remove the entry to disable automated requests. GitHub write access is separate. Source checks establish provenance, not file safety.

For exceptions, apply a reviewed correction manually or register a new source and have the
contributor resubmit. Closing or editing the issue never authorizes a change. Check the
board before retrying a failed run. A release and claim removal publish in one commit.
