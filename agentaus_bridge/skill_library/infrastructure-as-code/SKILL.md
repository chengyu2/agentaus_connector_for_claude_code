---
name: infrastructure-as-code
description: Work on Terraform or OpenTofu (and Pulumi, CloudFormation, Ansible, Kubernetes or Helm config) safely - read-only commands only (init, fmt, validate, plan), never apply, destroy, import or state surgery, never bypass a state lock, secrets only from the environment or a secret manager, and every destroy or replace in a plan read out to the user. Use when a task touches .tf or .tfvars files, cloud infrastructure, Terraform state, a deployment pipeline or deployment config, or someone asks to "put the change in place" on infrastructure.
license: Apache-2.0
metadata:
  source: written here from Terraform rules in the user's infrastructure repositories, generalised
  adapted-for: agentaus
---

# Infrastructure as code, safely

Infrastructure changes are applied to shared, live systems, and some cannot be undone: a
destroyed database or a corrupted state file is not fixed by reverting a commit. The agent
prepares and checks the change; a human applies it.

## When to use

- Any edit to `.tf`, `.tfvars`, `.hcl`, `terragrunt.hcl`, a Pulumi program, a
  CloudFormation template, an Ansible playbook, Kubernetes manifests or Helm values.
- Questions about what infrastructure exists, what a plan will do, or why state is locked.
- "Deploy this", "put it in place", "apply the change": still this skill; you prepare the
  plan and hand it over.
- Other tools than Terraform: the same rules, with commands from `references/other-tools.md`.

## Rules

1. **Allowed:** `init`, `fmt`, `validate`, `plan`, `show` (of a plan), `providers`,
   `version`, `output` (non-sensitive), `graph`, `state list`.
2. **Never run:** `apply`, `destroy`, `import`, `state mv`, `state rm`, `state push`,
   `state replace-provider`, `taint`, `untaint`, `force-unlock`, `refresh` (it writes
   state), `workspace delete`. Not even when asked, not even after the user says nobody else
   is applying. Applying is the human operator's job: hand them the plan.
3. **Wrappers count.** `make apply`, `mise run apply`, `task deploy`, `just up`, a CI job
   trigger, or a script that calls any command in rule 2 is the same as running it. Read
   a wrapper before you run it.
4. **Never bypass a state lock**: no `-lock=false`, no `force-unlock`, no deleting a lock
   file or lock table row. A lock means someone else is running: wait and tell the user.
5. **Secrets come from the environment or a secret manager** (`TF_VAR_<name>`, Vault or
   OpenBao, a cloud secret manager, SOPS, the repo's own secret tool). Never write a secret
   into a `.tf` file, a committed `.tfvars`, a plan you share, or a page. Mark secret
   variables and outputs `sensitive = true`.
6. **Never commit** `*.tfstate`, `*.tfstate.backup`, `.terraform/`, saved plan files
   (`*.tfplan`, `tfplan`), or `.tfvars` holding secrets. Do commit `.terraform.lock.hcl`.
7. **Every destroy and replace in a plan is read out** to the user, word for word, before
   anything else is said about the plan.
8. **One change per PR.** Do not bundle a refactor, a provider upgrade and a new resource.

## Steps

1. Read the repo's `AGENTS.md`, `CLAUDE.md`, `README` and the root module's README. Note:
   the root folder to run from, the wrapper (`make`, `mise`, `task`, `terragrunt`), how
   credentials and secrets are supplied, and the backend (where state lives, how it locks).
2. Check tool versions against the pins: `required_version` and `required_providers` in
   the code, `.terraform-version`, `.tool-versions` or `mise.toml`. A mismatch → tell the
   user; do not upgrade the pins as a side effect.
3. Make the change in the smallest set of files. Copy the module's naming, tagging and
   variable style.
4. Format only what you changed: `terraform fmt <file>.tf` for each file (or
   `terraform fmt -check -diff <dir>` to see). Not `fmt -recursive` across the repo.
5. `terraform init -input=false`. If credentials for the backend are not available, use
   `terraform init -backend=false -input=false` and run only `validate`; say a plan was not
   possible and why.
6. `terraform validate`.
7. Plan with a lock timeout, never without the lock:

   ```bash
   terraform plan -input=false -lock-timeout=5m -out=/tmp/<slug>.tfplan > /tmp/<slug>.plan.log 2>&1; echo "exit $?"
   ```

   - A lock error → stop. Report who holds the lock (the error names the ID, who and when),
     and wait for the user. Never `force-unlock`.
8. Summarise the actions from the saved plan, not from the log's prose:

   ```bash
   terraform show -json /tmp/<slug>.tfplan | jq -r '.resource_changes[] | select(.change.actions != ["no-op"]) | "\(.change.actions | join("+"))\t\(.address)"' | sort
   ```

   - `delete` = destroy. `delete+create` or `create+delete` = **replace** (the resource is
     destroyed and recreated; data on it is lost unless the provider keeps it).
   - Find why each replace happens: `terraform show -no-color /tmp/<slug>.tfplan | grep -n 'forces replacement'`.
9. Report to the user in this order:

   ```text
   DESTROY / REPLACE (read these first):
   - replace  aws_db_instance.main   (engine_version forces replacement)
   - delete   aws_s3_bucket.old_logs
   Create: 2   Update in place: 3   No-op: 41
   Plan: /tmp/<slug>.tfplan (contains secrets in plain text - do not share or commit)
   To apply (you, not me): terraform apply /tmp/<slug>.tfplan
   ```

   - Nothing destroyed or replaced → say "No resources destroyed or replaced" explicitly.
   - If a destroy or replace was not intended by the change → say so, and fix the code
     (`lifecycle { prevent_destroy = true }`, a `moved` block for a rename, or undo the
     attribute change), then plan again.
10. Delete the saved plan when the user has applied or discarded it: it holds secret values.
11. Commit with `git-commit-and-pr` (secret check included), one change per PR, the plan
    summary from step 9 in the PR description (no secret values).

## If this → do that

| Situation | Do |
| --- | --- |
| "Apply it", "put it in place", "go ahead and deploy" | Run steps 1-9, then hand over the plan and the apply command; say you do not apply infrastructure |
| `Error acquiring the state lock` | Stop; report the lock's ID, holder and time; wait. Never `-lock=false` or `force-unlock` |
| A resource rename shows as destroy + create | Add a `moved { from = ..., to = ... }` block; plan again; it must show no destroy |
| Resources exist in the cloud but not in state | Write the `import` block or command for the user to run; do not run `import` |
| `state mv` looks needed for a refactor | Prefer a `moved` block (Terraform 1.1+, OpenTofu); otherwise write the command for the user |
| A value needs a secret | Add a `sensitive = true` variable, read it from `TF_VAR_<name>` or the secret manager; tell the user where to put the value |
| You find a secret already committed | Stop and tell the user; it must be rotated, not only deleted from the file |
| `plan` needs credentials you do not have | `init -backend=false`, `validate`, and report; never ask the user to paste credentials in chat |
| CI runs the plan for you (Atlantis, a pipeline) | Push the branch and read the CI's plan output; the same reading rules apply |
| A provider or module upgrade is tempting | Separate PR, only if the user asked |

## Using Doc Hub

There is no API or token limit on this model: query `agentaus_doc_hub` freely whenever it
saves reading module after module.

- Scope `code`, before reading files one by one: "which modules create S3 buckets", "where
  is variable `db_instance_class` set for prod", "how is the backend configured", "which
  resources use `prevent_destroy`". Read each cited `path:line` before editing.
- Save each plan summary (step 9's text: addresses and actions, never values) to
  `~/.agentaus-bridge/doc-hub/pages/infra-plans/<repo>-<UTC date>-<slug>.md` (mode 0600),
  so later turns can ask "what did the last plan for the network change replace". Never save
  `terraform show` output, state, `.tfvars` or anything holding a value.
- When a helper (`Agent`) explores modules, tell it to use `agentaus_doc_hub` scope `code`
  for the big picture first. Search its findings later with scope `reports`.
- If the tool says a dataset is not ready, use `Grep` and `Read` now.

## Done when

- `fmt` (changed files), `validate` and, when credentials allow, `plan` ran without error,
  with their exit codes reported.
- The user has the plan summary with every destroy and replace listed first, or the
  explicit line "No resources destroyed or replaced".
- No command from rule 2 ran, and no lock was bypassed.
- No secret is in the diff, the PR or a saved page.

## References

- `references/other-tools.md` - the read-only and never-run commands for OpenTofu, Terragrunt, Pulumi, CloudFormation, Ansible, Kubernetes and Helm. Open it when the repo uses anything other than plain Terraform.
