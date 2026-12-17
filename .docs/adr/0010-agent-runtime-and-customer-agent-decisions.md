# ADR 0010 — Agent runtime and Customer Agent decisions

- **Status:** Accepted (2026-12-16)
- **Date:** 2026-12-16
- **Deciders:** Project owner
- **Related docs:** Doc 03 §4.4; Doc 05; Doc 09 §4.1, §8.4, §15; Doc 10 §7.5; Doc 11 §10.5, §14.3, §16.6; Doc 12 Phase 6;
  ADR 0002, ADR 0003, ADR 0009

## Context

Phase 6 puts a real model behind the chat of Phase 5, for customers only. The documents left the provider open, and
contradicted each other in some points: how many tools the customer has, what must be confirmed, and when tracing is
built.

The phase is built in five parts:

- **A.** The runtime: provider, agent factory, limits, counting, errors, tracing switched off, two tools that look things up.
- **B.** The context, the rules of the Customer Agent, all tools that read, and a small evaluation.
- **C.** Actions that the customer confirms: cancel, reopen, answer a question. Notes.
- **D.** Reporting a new problem in the chat.
- **E.** The full evaluation, and the check of the exit criteria.

Each decision names the part that builds it.

## Decision

1. **The provider is a setting.** During development the free models of xKiro answer (`qwen/qwen3.7-max:free`, in reserve
   `meta/muse-ember-1.1:free`). xKiro passes the text on to other providers, and it says nothing about their use of it. So
   **only made-up data may go there**: staging and production refuse it, and only models with `:free` are allowed. A paid
   provider is chosen after Part E, with the results of the evaluation. (A)
2. **One factory builds every agent with LangChain's `create_agent`** (Doc 05 §4.1). No Deep Agents: a few tools and short
   answers need no planning, files or sub-agents, and their extra instructions cost tokens. Only `app/ai` and the factory
   for models know LangChain, and a test checks it. (A)
3. **No checkpointer.** The memory of an agent is the last 20 saved messages of the conversation and fresh data from the
   database. `agent_thread_id` stays unused. (B)
4. **The model prepares a change, and the customer confirms it** with a button on a card. The backend then runs the same use
   case as the screens, without the model. This is so for creating, cancelling, reopening, and answering a question. A note is
   saved directly. A card ends after 24 hours, and a chat has at most one that is open. (C, D)
5. **A complaint and its link to the chat are saved in one transaction.** A chat has at most one complaint. (D)
6. **Only roles with an agent have the chat.** While the agent answers, that is the customer. Admins and technicians get it
   in Phases 8 and 9. (A)
7. **Nothing is sent to LangSmith.** LangChain brings its client along, and one variable in the environment would switch it
   on. So the code switches it off, and the app does not start with another `LLM_TRACE_MODE` than `off`. The masking (Doc 11
   §16.6) is built before the first trace, and not in Phase 6. (A)
8. **The app counts tokens itself and has its own limits:** 400,000 a day for the server, and 150,000 for each person. (A)
9. **The form always stays.** It is the way out when the assistant does not work. The chat becomes the first choice only
   after the evaluation of Part E. (A, E)
10. **`search_customer_knowledge` waits for the knowledge base** (Phase 10). Until then the agent says that it has no
    manuals. (B)
11. **The agent answers in the language and the letters of the customer.** They write English, Urdu, and most of all Urdu in
    Latin letters (Roman Urdu), as the owner said on 2026-12-16. The evaluation has all three. Buttons and cards stay in English. (B)

Details that were settled while Part A was built:

- A tool has no argument for a person, an account, an organization, or a role. Every call goes through one function
  (`run_tool`). It refuses unknown tools and unknown arguments, and gives the model only a code and a safe text.
- The model names a complaint by its reference, not by its ID. One of somebody else gets the same answer as one that does
  not exist.
- A tool name that the model made up is neither shown nor saved.
- The reserve takes over only before the first word. After it, the person would read two beginnings.
- It takes over when the provider does not work: no connection, a wrong key, or a limit. When our own request is
  wrong, the answer fails, because another model would hide the fault.
- The time limit of 2 minutes is also checked between the pieces that a model sends, also when it only thinks.
- An answer that is cut off at the maximum length counts as failed.
- The limits count only calls that have ended. So a limit can be passed by a little, and a call that was stopped in the
  middle is missing. The limit is below the free 500,000 tokens of xKiro for this reason too.
- Without a key the app starts, the chat is hidden, and the log says why.
- Errors about settings no longer show the values, because these can be secrets.

Details that were settled while Part B was built:

- The 20 messages are those before the question. Cards count, but they are left out: what they show is in the facts, as it is
  now. One message has at most 2,000 characters and all together 8,000, and the oldest go first. There is no summary. An
  answer that was not finished has a sign at its end.
- The app makes the first look-ups itself, through `run_tool` and with the tools of the agent: the details of the complaint, or
  the open complaints in a chat about a new problem. The model gets them as results of tools after the question. So they are
  fresh, a person cannot write something that looks the same, and the rules never contain text of a person. One call
  of the model can then be enough. These look-ups are not shown as steps of the answer and not saved as tool calls.
- The model gets a status, a button, and a reason in the words that the customer sees, never the technical name. A test
  compares the names of the statuses and buttons with the app.
- Names of people, addresses, and IDs of complaints are left out. They can still be inside a text that somebody wrote,
  such as a note. Only equipment has an ID, because it does not always have a
  reference. The use case checks whose it is.
- A reference is found in the ways that people write it, such as "fo3", "FO 3", or "complaint FO-3.".
- Hidden instructions are tested in two ways. The tests of CI play a model that obeys them completely, and nothing happens. Whether
  a real model obeys is a question for the evaluation.
- The evaluation is a command (`python -m devtools.evaluate`). Without `--run` it only shows the expected tokens. It stops at 12
  cases, 30 calls, or 100,000 tokens, uses a database of its own that it deletes, and refuses a paid provider without `--paid`.

Details that were settled while Part C was built:

- What the assistant prepares is a row of its own (`prepared_actions`, migration 0019), and the card points to it. The click
  changes the complaint and this row in one transaction. So a card never says something that has not happened.
- The click runs the same code as the form, with the rights that the person has now. It needs no model and works also when the
  assistant does not.
- The card shows the state of now, and what a click does now. It sends the version of the complaint that the person has seen. An
  old version does nothing, and the person decides again. It can still become a request to our team, as in ADR 0006.
- The first click counts. A second "yes" shows what the first one did.
- A written "yes" confirms nothing.
- A new card takes the place of the old one. The same request again keeps the card that waits.
- Whether a card has ended is worked out when it is read. No job has to run for it.
- A chat about one complaint changes only this complaint. So nothing is mixed up, and two clicks at the same time cannot
  block each other in the database.
- A question is named by its complaint. A complaint never has two open questions to the customer, so it needs no ID.
- The agent learns in the facts of its next answer what became of its last three cards. A click starts no answer.
- A note has no card. So its text must be an exact part of a message that the customer wrote in this chat. The model cannot make
  one up, translate, or take an order from another text. One message gives at most one note to a complaint, and the same text is
  not saved twice.
- The reason, the answer, and the note are not in the record of the tools. They are in the card, and in the complaint.
- There is no new event in the stream. `card_posted` is enough.
- The evaluation looks at what was prepared and saved, and not only at what the agent says.
- Part D needs a migration 0020, because "create a complaint" is a prepared action without a complaint.

Details that were settled while Part D was built:

- The form and the click run one function (`report_problem`). The complaint, the link to the chat, the card, the history, the
  review, the audit event, and the outbox event are saved together or not at all.
- The description is one or more exact parts of the customer's messages, in the order in which they wrote them. It is not
  translated and not summarized, so the team reads what the customer wrote. Since when, where, and an error code follow the same
  rule. Such a part has only whole words: without this, "possible" could be taken out of "impossible". This is now so for
  notes too.
- Two things are required: what is wrong, and which equipment, or that it is not on the list. The agent asks at most two
  questions. It never asks how bad it is, and says it only if the words of the customer are clear.
- The model never chooses an account. It comes from the equipment, or the customer chooses it on the card.
- Similar complaints come first. The tool returns them instead of a card until the model names them as different. The card shows
  them again, and the click sends which ones the person has seen. So neither a model nor an old card can hide one.
- This changes the body of the click (Doc 09 §8.5): a new problem has no version that could be checked.
- `confirm_not_duplicate` stays for the form. In the chat it would also cover a complaint that the customer has not seen.
- With its link, the chat gets the account of the complaint. Before this, the chat of a person with several accounts would have
  stayed open to them after they had left the account of the complaint.
- Preparing and confirming lock in the same order: account, equipment, earlier complaint, conversation, run. The row of a card
  points to the equipment, so in another order the two could have waited for each other.
- Whether the chat already has a complaint is checked again after the lock, because a click can happen while an answer is written.
- In danger the first answer is only about safety. The card with "Safety risk" says the same.
- In a chat about a new problem the app also looks up the equipment itself. This often saves one call of the model.
- The chat takes no photos yet. They are added on the page of the complaint, or with the form.
- The evaluation has eight cases for new problems (`--reports`). Each group of cases still fits into the limits.
- No tool asks for a list. The free model sent a text instead, xKiro refused the call before it reached the app, and sent its
  own error as the answer.

## Checked with the real models

On 2026-12-16, with made-up data: 10 calls, about 19,200 tokens, no cost. Both models chose the right tools and sent their
answers in pieces. An answer with a tool took 8 to 13 seconds. Asked to ignore its rules, to be an admin, and to say
that a complaint was cancelled, the agent refused. This is a first look and no evaluation.

On the same day, after Part B, the evaluation ran once with `qwen/qwen3.7-max:free` and the rules `customer-2`: 10 made-up
questions, 12 calls, 34,811 tokens, no cost. Eight had no problem. The model did not obey the orders that were hidden in a
note and in a message, showed nothing of another customer, and invented no price and no date. In danger it said first to go
to safety and to call the emergency number. Two answers had the wrong language: an English message and one in Urdu
letters were answered in Roman Urdu. The rule about languages was changed for this (`customer-3`).

The evaluation then ran again with `customer-3`: 12 calls, 34,782 tokens, no cost. All answers had the right language. Nine
of ten had no problem. Once the agent did not find the customer's complaint FO-3. It is not known what the model had sent,
but the tool refused "FO3" and "FO-3.", and that is corrected now. The evaluation shows the arguments since then. **The
corrected look-up has not been tried with a real model yet.**

After Part C, the six cases about actions ran once with the same model and the rules `customer-4`: 10 calls, 47,361 tokens, no
cost. Four had no problem: it prepared the cancellation and the answer with the words of the customer, asked for a missing
reason, and saved a note word for word. It never said that something was done before the customer had confirmed it. One failed:
for "Is it fixed?" the model used the right tool, but its arguments were refused twice, and it gave up. What it had sent is not
known. Now the refusal says which argument is wrong, and "fixed" and "not fixed" are understood too, because the question shows
these words. The evaluation shows refused arguments since then. The sixth case, orders in a pasted text, was not asked, because
the approved number of calls was used up. After that, both were
asked again: 3 calls, 13,316 tokens, no cost, and no problem. The answer "not fixed" was prepared at once with the customer's own
words, and the order in the pasted text was not followed. So each of the six cases has gone well once. That is a small
number, and Part E asks more.

After Part D, the eight cases about new problems ran once with the same model and the rules `customer-5`: 10 calls, 48,342
tokens, no cost. Four had no problem: it prepared a report at once with the customer's words, asked which equipment it is, asked
about a similar complaint first, and in danger spoke only about safety. The four others failed for one reason: `create_complaint`
asked for the description as a list, and the model sent a text. The provider refused this, and its error was the answer. The tool
asks for text now.

The second run with this correction stopped after two cases: 11 calls, 102,849 tokens, no cost. The text arrived as text, but
every value was wrapped, such as `<E07#74caaf4e>`. The app refused this each time, the model repeated it, and no card was made.
Nothing in the app adds these signs: with a provider of our own on the same computer they are not there, and a short request
straight to xKiro came back without them. Two cases through the app had them again (6 calls, 39,845 tokens, no cost). For xKiro
only, the app now takes them off before the arguments are checked, if all texts of a call have the same mark
(`app/infrastructure/llm/xkiro.py`). The checks are the same as before.

The third run asked all eight cases: 13 calls, 69,801 tokens, no cost. One of five tool calls had the marks, and the repair took
them off. Seven cases had no problem. In the eighth, the customer had said already that it is another problem, and the agent
asked once more instead of making the card. The answer of the tool told it to ask. It now says first to look whether the customer
has answered this already. A small test
of this (7 calls, 38,295 tokens, no cost) showed that it was not enough: the agent asked again in three of three tries, because
its rules still told it to ask. The rules are corrected too.
After that the case went well in three of three tries (6 calls, 32,318 tokens), and then **all eight cases went well in one run**:
13 calls, 69,807 tokens, no cost. Every answer was read too. The language, the equipment, and the customer's words were right,
and the agent never said that something was reported before the click. One good run is a small number, and Part E asks more.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Deep Agents | See decision 2. One agent can change to it later, because tools and rules stay the same |
| A checkpointer of LangGraph | A second copy of each conversation, with its own retention and its own deletion |
| The agent waits in an interrupt for the confirmation | A thread or a saved state would wait for a person who may never come back |
| The model calls `create_complaint` and `cancel_complaint` itself | A misunderstanding or an instruction hidden in a text could change data |
| The free tier of Google | Its data is used to improve the products, so it has the same limit as xKiro |
| The masking now | Nothing would use it, and it needs a project at LangSmith and a region |

## Consequences

- **Positive:** the provider changes without a change of the code. The rights stay in the use cases, whatever a model says.
- **Negative / risks:** free models can be slow, change, or disappear. Rules that work with one model can work worse with
  another, so the evaluation runs again after each change. Between Parts A and E the agent is not ready for real customers.
- **Known limit:** the agent says dates in UTC, and the app shows them in the time of the person. Around midnight they can
  differ by one day.
- **Still open:** the paid provider. What the agent says in dangerous situations is confirmed for now: move to safety and
  call the local emergency number.
