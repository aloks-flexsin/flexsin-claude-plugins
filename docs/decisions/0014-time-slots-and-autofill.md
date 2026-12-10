# 0014: Now: a time slot and a note in, everything else guessed

Status: **accepted** (2026-12-10, decided with the owner). Builds on 0001 (central service), 0008 (no shared secrets),
0010 (the Supervisor; §7, what needs a person) and 0012 (autonomy by default).

## Context

Central records work well (My to-dos, My work, timesheets), but no page answers "what should I do right now?", and a
to-do needs tokens (`!1`, `#label`, `@project`) to be filed. People skip the fields, and an unfiled to-do is hard to
find again. The owner asked for an easier way in: type only **a time slot and a note**, see a live day calendar,
and let central decide the project, priority and labels, including when the note gives no context.

## Decisions

1. **Now is the home page** (`/now`): the present slot big, the next one beside it, and the day as a timeline with a
   line at the present minute. My work and My to-dos stay as they are.
2. **A slot is the fields a to-do already has**: `due_on` and `due_time` are the start and `est_minutes` the length.
   There are no new slot columns, so planned hours, the timesheet and MCP keep working unchanged.
3. **Typed tokens always win**; autofill fills only the fields that are still empty.
4. **Rules first.** The first guesser (`autofill.py`) is deterministic and local. It uses word overlap weighted by
   rarity against the person's projects, past to-dos and recent tasks, plus a small keyword list for priority and
   labels. It is free, instant, and never sends anything out.
5. **Always file, show doubt.** A to-do is always filed with the best guess. A field guessed below 0.5 confidence
   shows a dashed `?` chip; one click corrects it, and a corrected to-do counts double in later guesses.
6. **Every guess is kept** (`todo_guess`): the source, the fields it filled, the confidence per field and what the
   person changed. This is the ground truth for comparing guessers.
7. **An LLM is next, behind a switch, and needs a person.** The plan is a free Groq model (an OpenAI-compatible
   API). It would run side by side with the rules in a `compare` mode that alternates which guess is shown, and
   `CENTRAL_AUTOFILL` (`rules` | `groq` | `compare`, default `rules`) would choose. Sending to-do text to an outside
   service is a privacy question, and the key is a new secret (0010 §7, 0012), so a person adds `GROQ_API_KEY` to the
   deployment. Only the redacted note (`ingest.redact_text`), project names and the person's own labels would go out.
   Any failure falls back to the rules.

## Consequences

- People enter less and find more. Wrong guesses are visible and cheap to fix, and each fix teaches the next guess.
- Central still holds no shared secret until a person opts in to the LLM (decision 7).
- `python -m central init-db` adds `todo_guess`. Until then the page works and keeps no guesses.
