# Posting the review to a pull request (optional)

Only do this when the user asked for the review to be posted. Posting sends a message
on the user's behalf, so show the comment text and get a clear yes first.

## Rules

- **Never approve.** Always `event: "COMMENT"`, never `APPROVE`; use `REQUEST_CHANGES`
  only if the user asked for it. Only a human approves.
- **Never merge or decline** a PR from a review.
- **Nothing survived verification → post nothing.** Tell the user; a clean PR needs no noise.
- **One atomic review** with all inline comments, not a stream of single comments.
- **No repeats:** no point another reviewer already made.
- A PR authored by the account `gh` is logged in as accepts only a `COMMENT` review.
- The repository's own rules (`CLAUDE.md`, `AGENTS.md`) win, for example "post as pending".
- No emojis.

## GitHub: one review with inline comments

1. Check the PR is still open: `gh pr view <n> --json state,isDraft`. If it closed
   while you were reviewing, tell the user and stop.
2. Get the full head SHA: `gh pr view <n> --json headRefOid --jq .headRefOid`.
3. Get `owner/repo`: `gh repo view --json nameWithOwner --jq .nameWithOwner`.
4. Write the review as JSON to a file. Each inline comment needs a `path` and a `line`
   that is part of the diff; `side: "RIGHT"` for added lines; `start_line` + `line` for a
   range.

   ```bash
   cat > /tmp/review.json <<'EOF'
   {
     "commit_id": "<full 40-character head sha>",
     "event": "COMMENT",
     "body": "<1-3 sentence design assessment, then the Critical/High items in one line each>",
     "comments": [
       {"path": "src/upload.py", "line": 88, "side": "RIGHT", "body": "The retry loop has no upper bound; a persistent 503 retries forever. Cap it (for example three attempts) and re-raise."},
       {"path": "src/api.py", "start_line": 40, "line": 46, "side": "RIGHT", "body": "..."}
     ]
   }
   EOF
   ```

5. Show the user the body and the comments. On a yes, post it:

   ```bash
   gh api -X POST repos/<owner>/<repo>/pulls/<n>/reviews --input /tmp/review.json --jq .html_url
   ```

   - Do not use `-f 'comments[0][path]=...'` flags: `gh` sends them as an object with string
     keys instead of an array, and GitHub answers `422`. Always `--input` a JSON file (or
     `--input -` with the JSON on stdin).
   - `422` naming a line → that line is not in the diff; move the comment to the nearest
     changed line or into the body.
6. Report the review URL.

## Bitbucket: pending (draft) comments

On Bitbucket, team review comments are posted as **pending**, so the user reads and
publishes them; never publish them yourself.

- One `POST .../pullrequests/<id>/comments` per finding, with a JSON file:
  `{"content": {"raw": "..."}, "inline": {"path": "src/app.js", "to": 42}, "pending": true}`.
- The overall assessment: the same call without `inline`, also `"pending": true`.
- Authentication and paths: the `team-repo-pull-requests` skill's Bitbucket reference.
- Tell the user the pending comments are waiting on the PR page for them to publish.

## Summary comment instead of a review (when the user asks for one)

Use links with the full SHA, so they stay correct after new pushes:

```text
https://github.com/<owner>/<repo>/blob/<full-40-char-sha>/<path>#L<start>-L<end>
```

- At least one line of context before and after: for a finding on lines 5-6, link `#L4-L7`.
- A link containing `$(git rev-parse HEAD)` will not work: GitHub renders Markdown and never
  runs commands. Paste the literal SHA.
- Post with `gh pr comment <n> --body-file <file>`.

```markdown
### Code review

Found 3 issues:

1. <brief description> (CLAUDE.md says "<quoted rule>")

https://github.com/<owner>/<repo>/blob/<sha>/<path>#L<start>-L<end>

2. <brief description> (bug: <file and code snippet that causes it>)

https://github.com/<owner>/<repo>/blob/<sha>/<path>#L<start>-L<end>
```
