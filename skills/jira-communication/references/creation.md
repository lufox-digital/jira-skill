<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
<!-- SPDX-FileCopyrightText: Lufox Digital GmbH -->

# Issue Creation — Advanced

## When to load

Load this reference whenever the user wants to create a sub-task (`--parent`), set a custom reporter, attach components, or pass custom-field values on create via `--fields-json`, when the duplicate list printed before a create needs explaining, and for admin-scope work: creating a project (`jira-create.py project`) or looking up, creating and linking Tempo customers and accounts (`tempo-account.py`).

## Duplicate check before create

Before `jira-create.py issue` creates anything, and also under `--dry-run`, it searches every project for issues that may already describe the same thing:

```text
created >= -14d AND statusCategory != Done AND (text ~ "google" OR text ~ "shop" OR …) ORDER BY created DESC
```

The terms are the summary's words of four or more characters, lowercased, without English and German stop words and without pure numbers, at most ten. A token such as `redirect_uri_mismatch` stays whole; `shop.example.org` becomes `shop` and `example`. The search fetches the newest 200 matches and shows, on stderr, the five whose summaries share the most terms, newest first on a tie. A match that shares only one term is not shown, unless the summary has only one term. With `--parent`, the parent and its other sub-tasks are not listed. When more than 200 issues match, the line `Duplicate check: only the newest 200 matches were compared, older ones were not` follows, with or without a hit.

```text
Possible duplicates (created in the last 14 days, not done):
  OTHER-12 [Open] Shop: Google login fails with redirect_uri_mismatch after example.org move (created 2026-01-15 20:28)
```

A finished search without a hit prints nothing. That is no proof that no duplicate exists: words are compared as written, so `login fails` does not match `failing logins`. The check only warns: the issue is created either way. To read the list before anything exists, run the same command with `--dry-run` and without `--quiet` first; if a hit is the same problem, comment there instead of creating. A hit from another project can have other readers, for example another customer. Comment there only if those readers may see everything in your comment. If they may not, or you do not know who can read that project, create the issue in the requested project, neither comment on nor link the other issue, and tell the user both keys: the new issue's and the other one's.

- `--no-duplicate-check` skips the search.
- A failed search, or a summary without any search term (`VPN is up`), prints `⚠ Duplicate check did not run, nobody searched for an existing issue: …` and the create goes ahead.
- `--json` adds `possible_duplicates` to the output of a real create (a list of `key`, `status`, `summary`, `created`; `[]` when no compared issue shares enough terms). A `--dry-run` prints text also with `--json`, and the list is on stderr. When more than 200 issues matched, `possible_duplicates_truncated` is `true`, and `false` otherwise. When nothing was searched, `possible_duplicates` is `null`, `possible_duplicates_truncated` is absent and `duplicate_check_error` names the exception type. With `--no-duplicate-check` none of these fields is present.
- `--quiet` skips the search, also with `--dry-run`, and does not say so.

Two shared common words (`shop`, `example`) can list an unrelated issue: judge each hit by its summary.

## Sub-tasks via `--parent`

```bash
# --type auto-resolves to the right sub-task issue type for the parent's project
PY=$(env -u VIRTUAL_ENV -u CONDA_PREFIX uv python find --system --directory "${CLAUDE_SKILL_DIR}" ">=3.11") && env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --python "$PY" "${CLAUDE_SKILL_DIR}/scripts/workflow/jira-create.py" issue PROJ "Fix flaky test" \
    --type Bug --parent PROJ-100
```

When `--parent` is provided, `jira-create.py` resolves the sub-task issue type from the project's issue-type catalog (matching on name, case-insensitive). The parent issue itself is not fetched — resolution is project-scoped: an exact match on the requested type wins, otherwise a substring match against sub-task names (e.g., `Task` → `Sub: Task`), otherwise the sole sub-task type if only one exists.

## Custom reporter

```bash
PY=$(env -u VIRTUAL_ENV -u CONDA_PREFIX uv python find --system --directory "${CLAUDE_SKILL_DIR}" ">=3.11") && env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --python "$PY" "${CLAUDE_SKILL_DIR}/scripts/workflow/jira-create.py" issue PROJ "User-reported bug" \
    --type Bug --reporter jane.doe
```

Value is the accountId on Cloud, the username on Server/DC. Resolve via `jira-user.py search` (see `fields-and-users.md`).

## Components

```bash
PY=$(env -u VIRTUAL_ENV -u CONDA_PREFIX uv python find --system --directory "${CLAUDE_SKILL_DIR}" ">=3.11") && env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --python "$PY" "${CLAUDE_SKILL_DIR}/scripts/workflow/jira-create.py" issue PROJ "Summary" \
    --type Task --components "Backend,API"
```

Components must already exist on the project.

## Custom fields on create

```bash
PY=$(env -u VIRTUAL_ENV -u CONDA_PREFIX uv python find --system --directory "${CLAUDE_SKILL_DIR}" ">=3.11") && env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --python "$PY" "${CLAUDE_SKILL_DIR}/scripts/workflow/jira-create.py" issue PROJ "Summary" \
    --type Task \
    --fields-json '{"customfield_SPRINT": 916, "customfield_EPIC": "PROJ-1940"}'
```

Sprint ID is an integer, not an array. Epic Link is the epic's issue key as a string.

## Combining flags

`--fields-json` wins over typed flags (`--assignee`, `--priority`, `--labels`, `--reporter`, `--components`) when the same field is set in both — the script merges the JSON payload onto the typed-flag payload (`fields.update(extra_fields)`). Use typed flags for the fields the CLI exposes directly, and reach for `--fields-json` only for the long tail.

## Admin-scope commands: `jira-create.py project` and `tempo-account.py`

```bash
PY=$(env -u VIRTUAL_ENV -u CONDA_PREFIX uv python find --system --directory "${CLAUDE_SKILL_DIR}" ">=3.11") && env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --python "$PY" "${CLAUDE_SKILL_DIR}/scripts/workflow/jira-create.py" project PROJ "Project Name" --from-project OTHERPROJ --lead jdoe
PY=$(env -u VIRTUAL_ENV -u CONDA_PREFIX uv python find --system --directory "${CLAUDE_SKILL_DIR}" ">=3.11") && env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --python "$PY" "${CLAUDE_SKILL_DIR}/scripts/workflow/tempo-account.py" account link 42 PROJ --default
```

`--from-project` copies the schemes (permissions, notifications, workflow, issue types), not the project settings, the role members or the Tempo account link. Four options cover what it leaves out:

- `--category NAME|ID` sets the project category. An unknown name aborts before anything is created and lists the categories that exist.
- `--assignee-type PROJECT_LEAD|UNASSIGNED` sets the default assignee for new issues.
- `--copy-roles` adds the groups and users of every project role of `--from-project` that the new project lacks. Members Jira already put there are skipped. It runs before `--bootstrap-issues`, because the bootstrap issue fails with "the default assignee does NOT have ASSIGNABLE permission" while the lead's group is missing from the roles. Role members decide who can see the project, customer groups included: `--dry-run` lists what would be copied, so check it first. The dry run prints one source member per line, and the real run prints the same lines marked `+ added`, `= already present` or `x failed`, so the two can be compared line by line.
- `--tempo-account ID|KEY` links that Tempo account as the new project's default account (what `tempo-account.py account link ID PROJ --default` does) and, with `--bootstrap-issues`, sets it on the bootstrap issue. The issue's account field is found by its Tempo field type, not by name or id. An unknown account, or one that is not OPEN (CLOSED, ARCHIVED), aborts before anything is created; keys are case-insensitive and an all-digit value is read as an id. With `--json` the output carries a `tempoAccount` object (`id`, `key`, `linked`, `default`, `bootstrapIssue`, `bootstrapField`, `bootstrapFieldSet`; `null` without the option). Without the option the command warns that no Tempo account is linked (in a `--dry-run` and in a run without `--json` or `--quiet`; a `--json` run reports `"tempoAccount": null` instead): the bootstrap issue then gets whatever Tempo falls back to.

```bash
PY=$(env -u VIRTUAL_ENV -u CONDA_PREFIX uv python find --system --directory "${CLAUDE_SKILL_DIR}" ">=3.11") && env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --python "$PY" "${CLAUDE_SKILL_DIR}/scripts/workflow/jira-create.py" project OPSPROJ "OPS Project Name" --from-project PROJ \
    --lead jdoe --copy-roles --category Support --assignee-type PROJECT_LEAD --tempo-account OPSPROJ \
    --bootstrap-issues --dry-run
```

`tempo-account.py account create` takes `--customer-key` for an account that belongs to a Tempo customer and `--category KEY` for the account category (e.g. `OPS`). Without `--customer-key` the account is created without a customer, open and non-global.

Read commands, to look up the numeric id `account link` needs or to mirror an existing account's customer, category and lead:

```bash
PY=$(env -u VIRTUAL_ENV -u CONDA_PREFIX uv python find --system --directory "${CLAUDE_SKILL_DIR}" ">=3.11") && env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --python "$PY" "${CLAUDE_SKILL_DIR}/scripts/workflow/tempo-account.py" account get OPSPROJ          # customer, category, lead, linked projects (* default)
PY=$(env -u VIRTUAL_ENV -u CONDA_PREFIX uv python find --system --directory "${CLAUDE_SKILL_DIR}" ">=3.11") && env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --python "$PY" "${CLAUDE_SKILL_DIR}/scripts/workflow/tempo-account.py" --quiet account get OPSPROJ  # just the numeric id
PY=$(env -u VIRTUAL_ENV -u CONDA_PREFIX uv python find --system --directory "${CLAUDE_SKILL_DIR}" ">=3.11") && env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --python "$PY" "${CLAUDE_SKILL_DIR}/scripts/workflow/tempo-account.py" account list --customer CUST --project PROJ
PY=$(env -u VIRTUAL_ENV -u CONDA_PREFIX uv python find --system --directory "${CLAUDE_SKILL_DIR}" ">=3.11") && env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --python "$PY" "${CLAUDE_SKILL_DIR}/scripts/workflow/tempo-account.py" customer list --search "Example"
```

`account get` takes a key (case-insensitive) or a numeric id; an all-digit value is always read as an id. `account list` skips archived accounts unless `--include-archived` is given. `--customer` and `--project` filter by key and can be combined. All read commands take the global `--json` and `--quiet`; reading needs the Tempo "Browse Accounts" permission only.

These exercise Jira Administrator / Tempo Administrator rights on whichever PAT is configured. On Jira Server a PAT carries the full permission set of the user who created it, so there is no separate, narrower credential for this — check before running these against an instance where that scope is not expected.
