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
11. **The agent answers in the language of the customer.** English is tested first. Buttons and cards stay in English. (B)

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

## Checked with the real models

On 2026-12-16, with made-up data: 10 calls, about 19,200 tokens, no cost. Both models chose the right tools and sent their
answers in pieces. An answer with a tool took 8 to 13 seconds. Asked to ignore its rules, to be an admin, and to say
that a complaint was cancelled, the agent refused. This is a first look and no evaluation.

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
- **Still open:** the paid provider; the languages of the customers; what the agent says in dangerous situations (for
  now: move to safety and call the local emergency number).
