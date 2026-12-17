# Allowed and forbidden commands by tool

The same rule everywhere: commands that read, check or preview are allowed; anything that
changes live infrastructure or state is the human operator's. Wrappers (`make`, `mise`,
`task`, `just`, CI triggers) count as the command they run.

| Tool | Allowed (read, check, preview) | Never run |
| --- | --- | --- |
| OpenTofu | `tofu init`, `fmt`, `validate`, `plan -out`, `show`, `state list` | `tofu apply`, `destroy`, `import`, `state mv/rm/push`, `force-unlock`, `refresh`, `taint` |
| Terragrunt | `terragrunt init`, `validate`, `plan`, `hclfmt --check`; `run-all plan` | `apply`, `destroy`, `run-all apply`, `run-all destroy`, `state` changes |
| Pulumi | `pulumi preview --diff`, `stack ls`, `config` (read), `stack output` (non-secret) | `pulumi up`, `destroy`, `refresh --yes`, `import`, `state delete/unprotect`, `cancel` |
| CloudFormation | `aws cloudformation validate-template`, `describe-*`, `create-change-set` then `describe-change-set` | `execute-change-set`, `deploy`, `create-stack`, `update-stack`, `delete-stack` |
| AWS CDK | `cdk synth`, `cdk diff` | `cdk deploy`, `cdk destroy`, `cdk bootstrap` |
| Ansible | `ansible-playbook --syntax-check`, `--check --diff` (against a host the user named), `ansible-lint`, `ansible-inventory --list` | a playbook run without `--check`, ad-hoc `ansible -m shell/command` on hosts |
| Kubernetes | `kubectl get/describe`, `kubectl diff -f`, `kubectl apply --dry-run=server -f`, `kustomize build` | `kubectl apply`, `create`, `delete`, `edit`, `patch`, `scale`, `rollout restart`, `drain` |
| Helm | `helm template`, `helm lint`, `helm diff upgrade` (plugin), `helm get values` | `helm install`, `upgrade`, `uninstall`, `rollback` |
| Nginx and similar config | `nginx -t` in a container or the CI validate step | reloading or restarting a live server |

## Notes

- A CloudFormation change set is a preview; creating it is allowed, executing it is not.
  Delete change sets you created and no longer need only if the user agrees.
- `kubectl diff` and `--dry-run=server` contact the cluster: make sure the current context
  (`kubectl config current-context`) is the one the user named before running them.
- `pulumi preview` and `terraform plan` may read secrets into memory and their saved
  outputs; never paste full preview output that shows secret values.
- Where CI owns deploys (manual pipeline steps, GitOps controllers), the agent's job ends at
  a merged-ready PR and a passing validate or plan job.
