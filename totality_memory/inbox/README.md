# Totality AI — Inbox

Drop **any document** here. The system will read it, understand what it contains,
and automatically update the right memory domains.

---

## What you can drop here

| File type | What the system extracts |
|-----------|--------------------------|
| LLM conversation (`.md`, `.txt`) | Decisions made, requirements discussed, risks raised, questions, ideas, action items |
| Meeting transcript (`.md`, `.txt`) | Everything from the meeting — decisions, risks, actions, stakeholder signals, open questions |
| Jira export (`.csv`, `.txt`) | Work items (stories, tasks, bugs) with status, priority, sprint, assignee |
| Requirements doc (`.md`, `.txt`) | Formal requirements with MoSCoW priority and acceptance criteria |
| Architecture / ADR (`.md`, `.txt`) | Architectural decisions with context, options, rationale, consequences |
| Personal notes / thinking (`.md`, `.txt`) | Ideas, questions, observations, quick captures |
| Any other text | General signal extraction — decisions, risks, questions, ideas |

---

## How to process

**CLI — process everything in the inbox:**
```bash
totality-intake                   # process all new files
totality-intake --dry-run         # preview what would be extracted (nothing created)
totality-intake --file my_doc.md  # process a single file
```

**Via MCP (ask Claude):**
> "Process the inbox"
> "What's in the inbox?"
> "Process this document: [paste content]"

---

## What happens to processed files

After processing, files are moved to `inbox/processed/` with a `.processed` suffix.
A processing report is created alongside each file showing exactly what was created.

---

## Tips

- **LLM conversations**: export from Claude / ChatGPT as markdown and drop here
- **Jira**: export issues as CSV from your Jira board, drop the CSV here  
- **Meetings**: paste the raw transcript — even messy ones — the system handles it
- **Your thinking**: just write freely. Stream-of-consciousness notes work fine.
  The system will find signals even in unstructured text.
- **Multiple topics**: one file can contain many topics. Everything gets extracted.
