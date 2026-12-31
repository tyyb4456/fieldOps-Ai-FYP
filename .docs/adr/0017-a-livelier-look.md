# ADR 0017 — A livelier look

- **Status:** Accepted
- **Date:** 2026-12-31
- **Deciders:** Owner
- **Related docs:** Doc 10 §14, §15, §17

## Context

The owner found the app boring. Every card was the same white box, amber was the only strong color in the content, and lists
began with a number like "FO-5" and not with what is broken. People should enjoy the app. It must stay readable in sunlight
and fast on a cheap phone.

## Decision

1. **A repair is a glass pipe that fills** from "Reported" to "Finished", the same for all roles. The steps are in one place
   (`features/complaints/progress.ts`), and the status stands beside the pipe in words.
2. **Each role has a color:** customers aqua, technicians orange, admins blue. It marks the current page and tints the
   background. Buttons and the pipe are the same everywhere.
3. **Equipment has a drawing.** Organizations name their types themselves, so the app looks for words in the name, and draws a
   general machine when it finds none. The drawing is only a decoration.
4. **Glass is only for the navigation of a phone and what a person presses or slides.** Never behind text to read, such as
   lists, tables and forms.
5. **Amber keeps its one meaning:** this waits for you.
6. **Headings use Gabarito** (`@fontsource-variable/gabarito`, OFL-1.1), served by us like Geist. It is the only new package.

It is built in five parts: the base, customers, technicians, admins, and last the chat, sign-in, empty and loading screens.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Glass on all cards | Striking | Hard to read, slow on cheap phones | Technicians work in sunlight |
| One color for all roles | Simpler | Areas still look the same | People with several roles do not see where they are |
| A type of drawing chosen by the admin | Always right | A new column and a new form | Words in the name are enough for now |

## Consequences

- **Positive:** the three areas can be told apart, and progress is seen without reading.
- **Negative / risks:** a drawing can be the general one when a name is unusual or not in English. The browser has to know
  `:has()`; an old one shows aqua in every area.
- **Follow-up work:** nothing sets the start time of a job yet, so technicians see no times. That is a part of its own, with
  the backend. A dark mode comes later, if at all.

## Documents updated

- Doc 10 §15 — colors of the roles, glass, headings, drawings and the pipe.
- `00_changelog.md` — revision 2.62.
