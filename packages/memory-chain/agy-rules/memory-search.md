---
trigger: always_on
description: Memory search of the tenant-pi kit for Antigravity CLI - when to run the skill memory-search
---
## Memory search

- Run the skill `memory-search` first, before you answer a question about the owner's own work, decisions, preferences, hosts, projects, tools or setup. Read its `SKILL.md` and run its one command. One command searches OpenViking, the LLM Wiki and Hermes together.
- Run it also when the prompt already shows recalled memories or wiki links: they are a partial sample, and the command searches all stores for this question.
- Make the command your first tool call after the read of `SKILL.md`, alone in its turn, before a file read, a search of the host files or another memory tool.
- After the memory search, answer from its excerpts. Read one hit in full only when the excerpts are not enough.
- Do not run the memory search when the question needs no stored fact (a calculation, a definition, new code), or when the files of the working folder answer it.
