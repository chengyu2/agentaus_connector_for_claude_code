# GitHub team repositories with `gh`

`{o}/{r}` is `owner/repo` from `gh repo view --json nameWithOwner -q .nameWithOwner`.

## Learn the conventions

```bash
# Base and head branches of the last 20 merged PRs
gh pr list --state merged --limit 20 --json number,baseRefName,headRefName \
  -q '.[] | "\(.number)\t\(.headRefName) -> \(.baseRefName)"'

# Rules that apply to a branch (readable with read access)
gh api repos/{o}/{r}/rules/branches/<branch> -q '.[] | .type'
```

- `pull_request` in the rules means changes need a PR; `required_status_checks` means CI
  must pass; `required_signatures` means signed commits.

## Create and confirm a draft PR

```bash
gh pr create --draft --base dev --head jdoe/ABC-123-retry-upload \
  --title "ABC-123 Retry uploads with backoff on 503" --body-file /tmp/pr-body.md
gh pr view jdoe/ABC-123-retry-upload --json number,state,isDraft,baseRefName,headRefName,headRefOid,url
```

- `headRefOid` must equal `git rev-parse HEAD`.
- Ready for review, only when the user says so: `gh pr ready <n>`.

## Conflicts and mergeability

```bash
gh pr view <n> --json mergeable,mergeStateStatus,baseRefName
```

- `mergeable: UNKNOWN` means GitHub has not computed it yet: wait 10 seconds and ask again,
  up to three times. Still test locally with `git merge-tree` before you trust it.
- `mergeStateStatus: BEHIND` means the base moved; `DIRTY` means conflicts; `BLOCKED`
  means a required review or check is missing.

## Approval and merge

```bash
gh pr view <n> --json author,reviewDecision,reviews \
  -q '{author: .author.login, decision: .reviewDecision, approvals: [.reviews[] | select(.state=="APPROVED") | .author.login]}'
gh pr checks <n>
gh api user -q .login            # your own account
```

- Merge only when an approval comes from someone other than the author and other than
  you, checks pass, and the user asked: `gh pr merge <n> --merge` (or `--squash`, matching
  recent PRs). Never `--admin`: it bypasses the branch rules.
- You cannot approve or request changes on a PR authored by the same account `gh` is
  logged in as; GitHub allows only a `COMMENT` review there.
