---
name: demo
description: One or two lines saying what this skill does and when CORTEX should load it.
---

# Demo skill (format reference)

Folders that start with `_` are ignored by the loader. Copy this folder to `skills/<name>/skill.md` to add a skill.

## Format
- Front matter between `---` lines with `name` and `description` (max two lines; only this is listed up front).
- Everything below the front matter is the body, returned by `read_skill` on demand.

## Body suggestions
- When to use it / when not to.
- Step-by-step instructions, commands and examples.
- Pitfalls and how to verify the result.
