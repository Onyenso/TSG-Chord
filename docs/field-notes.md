# Deployment field notes

Three real problems I hit building this on Chord. All times are WAT (UTC+1).

## 1. Tools are not told who is calling

**What happened.**

I wanted `check_watch` and `cancel_watch` to find a customer's watches without asking for anything, the way a shop assistant knows who they're talking to. So on Nov 12 I mounted a probe tool ([`chord/mcp_probe.py`](../chord/mcp_probe.py)) that saved every header and every piece of call metadata Chord sent, and called it twice from each of two separate simulator chats (threads `6af503fc959fb5635406cab3` and `6af537c3959fb5635406cada`, different `partner_…` participants). The goal was to compare calls within a chat with calls across chats and find what details are different and what's similar.

**How I found the cause.**

All four calls arrived with `_meta: null`, params holding only the tool name and the note, the same `mcp-session-id` for both chats, and generic headers (`user-agent: Java-http-client/23.0.2`). Chord keeps the two customers apart in its own threads, but none of that reaches the tool. If I had looked watches up by email alone, anyone who typed someone else's email could read or cancel their watch (an IDOR).

**Workaround.**

`create_watch` returns an unguessable 8-character watch code, also sent in the confirmation email. `check_watch` and `cancel_watch` need the code and the email together, and return the same "No watch matches that code and email" in every failure case, so they never reveal which part was wrong. Every email carries a signed cancel link.

**What I'd change in Chord.**

Pass a stable, opaque caller identity (thread or participant id) to MCP tools, for example in `_meta`, and document what a tool can and can't know about the customer.

Side note: a teammate can only have one simulator chat link, and creating a new one revokes the old one. Worth saying in the simulator docs, because it matters as soon as you test with two customers.

## 2. "Accepted" and "COMPLETED" don't mean the customer got the message

**What happened.**

My first plan was to send alerts as scheduled Chord MESSAGE tasks into the customer's WhatsApp chat. On Nov 8 the first live run of `test_chord_delivery --send` created `task_f6d887baad8245d39b5b7c5a9b8fd821`. Chord accepted it, but the task sat at `PENDING` with `retry_count: 2` of `max_retries: 3` and `last_error: payload.conversation_id is required`. My conversation id env var existed but was blank, and Chord took the task anyway and only failed when it tried to run it.

On Nov 12, with the real thread id, I tried both delivery routes:
- WHATSAPP, `task_6e5c2280409c4004bc336bf4d893ffcd`: FAILED with `whatsapp connector not enabled for workspace … — scheduled message not delivered`.
- DIRECT_LINE, `task_a6afde1ae0a54d52b226f8445685b559`: COMPLETED with no error. The message is in `GET /v1/threads/6af503fc959fb5635406cab3/turns`, but it never appeared in the simulator.

**How I found the cause.**

Listing the threads showed the simulator's thread has `channel_id: external_chat`, not `whatsapp`, so it is a partner chat bridge rather than a WhatsApp connector. The WHATSAPP route needs a connected WhatsApp number, and the bridge doesn't show messages the agent starts on its own. TSG confirmed it on Nov 11: "at this time, a scheduled message cannot reach the simulator."

**Workaround.**

The blank id was my bug: the client now refuses a blank `conversation_id` before calling the API. For alerts, I moved to Brevo email, and the agent can answer "any updates?" in chat through `check_watch`.

**What I'd change in Chord.**

Reject a blank `conversation_id` when the task is created, not at run time. Reject a destination that can't receive the message with a clear, non-retryable error instead of COMPLETED. And put a table of what each channel supports (simulator, partner apps, WhatsApp) next to the scheduling docs.

## 3. The agent said its own tool call "never happened"

**What happened.**

In both probe chats (Nov 12), the agent later claimed the first probe call "never happened".

**How I found the cause.**

The thread turns showed the call had run and returned `ok=true`. The model was answering from its memory of the chat instead of what actually happened. For this product that's a real risk: a customer asks "did you set up my watch?" and the agent says no when it did.

**Workaround.**

A rule in the skill: if the agent isn't sure whether something happened earlier, it calls `check_watch` to find out, and it never tells a customer an earlier action didn't happen without checking.

**What I'd change in Chord.**

Make the record of past tool calls in a thread available to the model, or at least let a skill refer to it, so the agent can check what it did instead of guessing.
