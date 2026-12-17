---
name: conda-python
description: Use Miniforge conda as the default Python environment for all Python work in the Agentaus bridge and Claude Code. Trigger whenever a task needs Python (running scripts, installing packages, creating environments, Playwright/browser automation, data processing, ML work) or when the user mentions conda, environments, venvs, or "which python". Ensures the bridge's non-interactive shell finds conda (its PATH does not load shell profiles), creates or reuses conda envs instead of system Python or ad-hoc venvs, and keeps environments reproducible.
license: Apache-2.0
metadata:
  adapted-for: agentaus
---

# Conda as the default Python environment

The user's machine runs Miniforge conda (installed via Homebrew). The interactive
terminal finds `conda` because `~/.zprofile` runs `brew shellenv`, but the Agentaus
bridge and Claude Code run non-interactive shells that do **not** load shell profiles,
so `conda` is often not on PATH there. This skill exists to make conda the default for
all Python work regardless of which shell is running.

## When to use

- Any task that runs Python: scripts, tests, data processing, scraping, browser
  automation (Playwright), ML, package installation.
- The user asks about conda, environments, "which python", or why a Python package is
  missing.
- The user asks to create, remove, or upgrade a Python environment.

## Rules

- **Always use conda envs for Python work.** Do not fall back to system Python,
  `python3`, or ad-hoc venvs unless the user explicitly asks.
- **Always put conda on PATH first.** Non-interactive shells do not load `~/.zprofile`.
  Every shell command that needs conda must start with:
  ```bash
  export PATH="/opt/homebrew/bin:$PATH"
  ```
  (or use the full path `/opt/homebrew/bin/conda` directly).
- **Prefer `conda run -n <env>`** over `conda activate` for one-off commands, because
  activation state does not persist across tool calls.
- **Reuse existing envs.** Check `conda env list` before creating a new one. The `ing`
  env (Python 3.13) already has Playwright + Chromium installed.
- **Never install into `base`.** Create a named env per project or purpose.
- **Keep credentials out of scripts.** Read secrets from files the user points at; never
  print them or write them into committed code.

## Steps

### 1. Make conda available

```bash
export PATH="/opt/homebrew/bin:$PATH"
conda --version
```

If `conda` is missing, install Miniforge:

```bash
brew install --cask miniforge
```

### 2. List existing environments

```bash
export PATH="/opt/homebrew/bin:$PATH"
conda env list
```

### 3. Create an environment (if needed)

```bash
export PATH="/opt/homebrew/bin:$PATH"
conda create -y -n <env-name> python=3.13
```

### 4. Install packages into an environment

```bash
export PATH="/opt/homebrew/bin:$PATH"
conda run -n <env-name> pip install <package>
```

For Playwright, also install the browser:

```bash
export PATH="/opt/homebrew/bin:$PATH"
conda run -n <env-name> python -m playwright install chromium
```

### 5. Run a script with an environment

```bash
export PATH="/opt/homebrew/bin:$PATH"
conda run -n <env-name> python /path/to/script.py
```

### 6. Upgrade conda itself or packages

```bash
export PATH="/opt/homebrew/bin:$PATH"
brew upgrade --cask miniforge        # conda itself
conda run -n <env-name> pip install --upgrade <package>
```

### 7. Remove an environment

```bash
export PATH="/opt/homebrew/bin:$PATH"
conda env remove -n <env-name>
```

## Notes

- Envs live under `/opt/homebrew/Caskroom/miniforge/base/envs/`.
- `conda run` inherits the current working directory, so relative paths in scripts work.
- If a script needs interactive input or a visible browser window, run it as a
  background task and tell the user to watch the window.
- The user's other Python environments (for example the `influenca` venvs used for video
  editing) are separate and should be left alone unless the user asks about them.
