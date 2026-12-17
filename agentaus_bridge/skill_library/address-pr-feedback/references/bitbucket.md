# Review feedback on Bitbucket Cloud

Authentication and the `B=https://api.bitbucket.org/2.0/repositories/{ws}/{repo}` shorthand
are as in the `team-repo-pull-requests` skill's `references/bitbucket-api.md`: use
`curl -sS --netrc`, never a token on the command line.

## PR head, base and builds

```bash
curl -sS --netrc "$B/pullrequests/<id>?fields=id,state,draft,author.uuid,source.branch.name,source.commit.hash,destination.branch.name,links.html.href"
curl -sS --netrc "$B/pullrequests/<id>/statuses?pagelen=50" | jq -r '.values[] | "\(.state)\t\(.name)\t\(.url)"'
```

`source.commit.hash` is a short hash: compare it as a prefix of `git rev-parse HEAD`.

## Every comment, all pages

```bash
url="$B/pullrequests/<id>/comments?pagelen=100&sort=created_on"
: > /tmp/pr-comments.jsonl
while [ -n "$url" ] && [ "$url" != "null" ]; do
  page=$(curl -sS --netrc "$url") || break
  printf '%s\n' "$page" | jq -c '.values[]' >> /tmp/pr-comments.jsonl
  url=$(printf '%s\n' "$page" | jq -r '.next // empty')
done
jq -r 'select(.deleted|not) | "\(.id)\tparent=\(.parent.id // "-")\t\(.inline.path // "-"):\(.inline.to // .inline.from // "-")\t\(.user.display_name)\t\(.inline.outdated // false)\t\(.content.raw | gsub("\n";" ") | .[0:120])"' /tmp/pr-comments.jsonl
```

- Run it with `bash` if your shell is zsh and the loop misbehaves.
- A comment with `parent` is a reply; group replies under their root to form threads.
- `inline.outdated: true` (when the field is present) means the commented lines changed
  since. Either way, compare the comment's date with your later commits and read the
  current code before working on it: it may already be fixed.
- Comments with `pending: true` are drafts not yet published; they are not feedback to act on.

## Save for Doc Hub

Write the threads as Markdown to
`~/.agentaus-bridge/doc-hub/pages/pr-feedback/<ws>-<repo>-pr-<id>.md` with mode 0600: one
`###` heading per thread (`id`, `path:line`), then each comment's author and text in a
fenced block. Start the file with the PR link, head commit and capture time.

## Reply in the thread

```bash
cat > /tmp/reply.json <<'EOF'
{"content": {"raw": "Fixed in abc1234: capped retries at three with backoff."}, "parent": {"id": 123456}}
EOF
curl -sS --netrc -X POST -H 'Content-Type: application/json' --data @/tmp/reply.json "$B/pullrequests/<id>/comments" | jq '{id, parent: .parent.id}'
```

- One reply per thread. Count them against your table.
- Never approve, decline or merge from this skill.
