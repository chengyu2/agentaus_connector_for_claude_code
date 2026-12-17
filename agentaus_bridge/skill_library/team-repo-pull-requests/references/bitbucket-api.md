# Bitbucket Cloud REST API for pull requests

Base URL: `https://api.bitbucket.org/2.0`. `{ws}` is the workspace, `{repo}` the repository
slug, both read from `git remote -v` (`bitbucket.org/{ws}/{repo}.git`).

## Contents

1. Authentication
2. Learn the conventions
3. Create, confirm and update a PR
4. Comments (pending for reviews)
5. Approvals, builds and merge
6. Traps

## 1. Authentication

- Prefer `~/.netrc` with a `machine api.bitbucket.org` entry and call `curl --netrc`.
  The credential never appears in the command line or in `ps`.
- If the user keeps the credential in environment variables, pass it through a config
  file on stdin, not as `-u user:token`:

  ```bash
  printf 'user = "%s:%s"\n' "$BITBUCKET_USER" "$BITBUCKET_TOKEN" | curl -sS -K - <url>
  ```

- Never print, echo or log the credential. Never write it into a page, a PR or a commit.
- `401` → credential missing or wrong; `403` → credential lacks the scope or the repo
  permission. Both: stop and tell the user.

Every example below uses `B=https://api.bitbucket.org/2.0/repositories/{ws}/{repo}` and
`curl -sS --netrc`.

## 2. Learn the conventions

```bash
# Destination and source branches of the last 20 merged PRs
curl -sS --netrc "$B/pullrequests?state=MERGED&pagelen=20&fields=values.id,values.source.branch.name,values.destination.branch.name" \
  | jq -r '.values[] | "\(.id)\t\(.source.branch.name) -> \(.destination.branch.name)"'

# Branching model: development branch and branch-type prefixes
curl -sS --netrc "$B/branching-model" | jq '{development: .development.branch.name, production: .production.branch.name, prefixes: [.branch_types[]? | {kind, prefix}]}'

# Branch restrictions (needs admin; a 403 here is normal - skip it)
curl -sS --netrc "$B/branch-restrictions?pagelen=100" | jq -r '.values[] | "\(.kind)\t\(.pattern)"'
```

- If the merged PRs all target `dev`, target `dev`, whatever the default branch is.

## 3. Create, confirm and update a PR

Write the request body to a file with a quoted heredoc, then send it with `--data @file`.
Never build JSON inline in zsh: quotes, `!` and `$var:r`-style modifiers break it.

```bash
cat > /tmp/pr.json <<'EOF'
{
  "title": "ABC-123 Retry uploads with backoff on 503",
  "description": "## Summary\n- Retry the upload client up to three times.\n\n## Test plan\n- [ ] `pytest tests/test_upload.py`",
  "source": {"branch": {"name": "jdoe/ABC-123-retry-upload"}},
  "destination": {"branch": {"name": "dev"}},
  "draft": true,
  "close_source_branch": true
}
EOF
curl -sS --netrc -X POST -H 'Content-Type: application/json' --data @/tmp/pr.json "$B/pullrequests" \
  | jq '{id, state, draft, link: .links.html.href}'
```

- If the description is long, build the JSON with `jq -n --rawfile body body.md --arg title "..." '{title: $title, description: $body, ...}' > /tmp/pr.json` so newlines and quotes are escaped for you.
- Confirm with a GET:

```bash
curl -sS --netrc "$B/pullrequests/<id>?fields=id,state,draft,title,source.branch.name,source.commit.hash,destination.branch.name,links.html.href"
```

  The short `source.commit.hash` must be a prefix of your `git rev-parse HEAD`.
- Update title, description, destination or draft state: `PUT "$B/pullrequests/<id>"` with
  only the fields to change (for example `{"draft": false}` when the user says it is ready).
- An existing PR for your branch: `GET "$B/pullrequests?q=source.branch.name=\"<branch>\"&state=OPEN"`.
  Pushing to the branch updates it; do not open a second PR.

## 4. Comments (pending for reviews)

```bash
# All comments, oldest first (paginate with .next)
curl -sS --netrc "$B/pullrequests/<id>/comments?pagelen=100&sort=created_on" \
  | jq -r '.values[] | select(.deleted|not) | "\(.id)\t\(.parent.id // "-")\t\(.inline.path // "-"):\(.inline.to // .inline.from // "-")\t\(.user.display_name)\t\(.content.raw | gsub("\n";" ") | .[0:120])"'
```

- Reply in a thread: body `{"content": {"raw": "Fixed in abc1234."}, "parent": {"id": <comment id>}}`.
- A **review comment for the user to publish** is pending:
  `{"content": {"raw": "..."}, "inline": {"path": "src/app.js", "to": 42}, "pending": true}`.
  `to` is a line in the new file; `from` is a line in the old file. The user publishes
  pending comments from the PR page.
- Never post a non-pending review comment on the user's behalf unless they asked for it.

## 5. Approvals, builds and merge

```bash
# Who approved (compare with the PR author and with yourself)
curl -sS --netrc "$B/pullrequests/<id>?fields=author.uuid,participants" \
  | jq '{author: .author.uuid, approvals: [.participants[] | select(.approved) | {name: .user.display_name, uuid: .user.uuid}]}'
curl -sS --netrc "https://api.bitbucket.org/2.0/user?fields=uuid"     # your own account

# Builds on the PR
curl -sS --netrc "$B/pullrequests/<id>/statuses?pagelen=50" | jq -r '.values[] | "\(.state)\t\(.name)"'
```

- Merge only after a non-self approval, passing builds, a clean local merge test, and the
  user's request:

```bash
cat > /tmp/merge.json <<'EOF'
{"type": "pullrequest", "merge_strategy": "merge_commit", "close_source_branch": true}
EOF
curl -sS --netrc -X POST -H 'Content-Type: application/json' --data @/tmp/merge.json "$B/pullrequests/<id>/merge"
```

  Use the strategy recent PRs used (`merge_commit`, `squash` or `fast_forward`). A `202`
  means the merge runs in the background: poll the URL in the `Location` header until it
  reports success, then `GET` the PR and confirm `state: MERGED`.
- Never call `/approve` for the user, and never call `/decline`: a declined PR cannot be
  reopened.

## 6. Traps

- The API has **no conflict flag** for a PR. Test the merge locally (`git merge-tree`).
- The PR diff endpoint (`/diff`) redirects: use `curl -L`.
- Paginated responses carry `.next`; follow it until it is absent before saying "no comments".
- `display_name` is not unique; compare accounts by `uuid`.
