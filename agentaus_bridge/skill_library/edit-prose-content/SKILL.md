---
name: edit-prose-content
description: Change human-readable content in a git repository - legal documents, terms, privacy policies, marketing copy, FAQs, YAML or JSON content files, Markdown or MDX docs - with surgical in-context edits, a cross-reference sweep and a grammar read-back, mirrored into every language variant. Use when asked to change wording, remove or rename a term, add or delete a clause, fix grammar, or align content across languages or pages.
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: the user's own content-modification skill, generalised (no file names, no fixed second language)
---

# Edit prose content without breaking it

A regex or global find-and-replace on prose changes the word and breaks the sentence: a list
keeps a stray "or", a clause number points at a clause that no longer exists, one language
still names a term the other dropped. This procedure finds every occurrence, edits each one in
its own context, and reads the result back.

## When to use

- "Remove X from the terms", "rename this product everywhere in the copy", "add a clause about Y", "fix the grammar on the FAQ page".
- Content in `.md`, `.mdx`, `.txt`, `.html`, `.yaml`, `.yml`, `.json` content files, or translation files.
- Aligning one page or language with another.
- Not for: renaming a code identifier → that is a refactor; use the project's tools and tests.
- Not for: a `.docx` or `.pdf` → load `office-files`.

## Rules

- **No regex or blind replacement for content.** No `sed -i`, no `re.sub`, no editor "replace all", no one-line script that swaps a term across files. Each occurrence sits in a different sentence and needs its own edit.
- **Edit in context.** Read the whole paragraph, list or clause around each occurrence before changing it. Use `Edit` with the full sentence or clause as `old_string`, never the bare term.
- **Change only what must change.** One changed sentence beats a rewritten paragraph. Keep the surrounding structure, punctuation and meaning.
- **Sweep cross-references.** Before deleting or renaming a term, clause or section, search the whole repository, in every language, for its name, its defined-term form, its number ("clause 9.3", "section 4(b)") and its anchor or slug (`#refunds`). Update or remove each reference.
- **Read the grammar back.** After each edit, read the full sentence. A list that lost an item must not keep a stray comma, "or" or "and". A sentence that lost a clause must still parse. If it does not, rewrite that sentence minimally.
- **Mirror every language variant that exists.** Find the variants first (folders such as `en/`, `fr/`, `id/`, files such as `en.json`, `messages.de.yaml`, front matter `lang:`). Apply the same change in meaning to each. If you cannot write a language well, make the change, mark it in your report for a native reviewer, and never leave a variant still naming the removed term.
- **Keep the file valid.** YAML indentation and quoting, JSON commas and escapes, MDX components and front matter must still parse.
- **There is no API or token limit on this model.** Use it for checks: re-run every sweep after the last edit, and start a helper (`Agent`) per language to read back its files when there are many.

## Steps

1. **Survey.** `Grep` the repository for the term, its plural and possessive forms, its defined-term spelling and any clause or section number tied to it. Use `-i`. Include translation folders and content data files. Write the list: file, line, language.
2. **Find the language variants.** List each content file's counterparts in the other languages. A variant with no match for the term may still need the change in its own words: search it for the translated term.
3. **Read context.** For each occurrence, `Read` the whole paragraph, list or clause.
4. **Plan each edit.** Per occurrence, choose one: remove the term from a list, delete a whole clause, rewrite one sentence, or rename. Note which other sentences refer to it.
5. **Edit surgically.** One `Edit` per occurrence, anchored on the full sentence or clause.
6. **Fix references.** Search again for the removed term, the old clause number and the old anchor. Renumber later clauses only if the document numbers them by hand, and then fix every reference to the renumbered ones.
7. **Mirror.** Repeat steps 3-6 in each language variant.
8. **Verify** (next section).
9. **Report.** Show each edited paragraph in full (not just the changed line), the list of files, and anything left for a native speaker or the user to decide.

## Verify

- `Grep` for the removed or old term in every language: zero hits, or only the hits you meant to keep (say which).
- `Grep` for the old clause numbers and anchors: no dangling reference.
- `Grep` for placeholders you may have left: `TODO`, `TBC`, `XXX`, `[`.
- Parse every changed data file: `python3 -c "import json,sys; json.load(open(sys.argv[1]))" <file>`; `python3 -c "import yaml,sys; yaml.safe_load(open(sys.argv[1]))" <file>` (PyYAML).
- Run the repository's own build, lint or tests if it has them (`npm run build`, `make`, the docs build).
- `git diff` and read it: every hunk is a change you planned.

## Using Doc Hub

- For a large content repository, ask `agentaus_doc_hub` with scope `code` first: "where is the refund policy described, in every language?" It returns `path:line` citations from the indexed repository. Then `Grep` and `Read` those places; Doc Hub finds, `Grep` confirms.
- Doc Hub's index can lag behind edits made in this session: the final zero-hit sweep is always `Grep`, never Doc Hub.
- If the tool says the dataset is not ready, use `Grep` and `Read` only.
- In a helper's brief (one per language), tell it to use `agentaus_doc_hub` for the big picture before reading files one by one.

## If this → do that

- "Remove 'Premium Support' from the terms" and it appears in a list "email, chat, or Premium Support" → edit to "email or chat", not "email, chat, or".
- Deleting clause 9.3, and clause 12.1 says "subject to clauses 9.2 and 9.3" → change 12.1 to "subject to clause 9.2".
- A term appears in a YAML string with quotes and in an MDX component prop → edit each in place; re-parse the YAML and build the MDX.
- The English page changed and the French page has a different sentence for the same idea → change the French sentence in meaning, not word for word; flag it for review if unsure.
- The user asks for a quick global rename across 40 files → still edit each occurrence in context; batch the `Edit` calls, but check each sentence.
- A term also appears in code (`premiumSupport` in a component) → leave code alone unless asked; list it in the report.

## Anti-patterns

- `sed -i 's/Term//g'` across files.
- Replacing a short word that also appears inside other words or phrases.
- Deleting a clause without searching for its number.
- Editing one language and leaving another stale.
- Leaving a trailing comma, "or", "and", or a doubled space after removing a list item.

## Done when

- The sweeps in "Verify" show no stray old term, reference or placeholder, in any language.
- Every changed data file parses, and the repository's build or tests pass (or you said there are none).
- The report shows each edited paragraph in full and names every file changed.
