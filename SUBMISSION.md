# Slot (demo) device watch: submission

**Role preference:** Forward-deployed Engineering first, Technical Product Management second.

## The problem

I picked this because I lived it. Saving up for a MacBook took months, and over that time I kept messaging different Instagram vendors to ask if anything had come in at my budget, until I got too shy to keep asking and wished something would just tell me.

Slot (demo) is a phone and laptop reseller in Aba and Lagos that sells mostly over WhatsApp (the stock and prices in this build are invented, and it is not affiliated with Slot Systems Limited). The repetitive pain for its customers isn't "answer my question once", it's "I have to keep re-asking the same question every few days", so a customer can now tell the Slot teammate "watch MacBook Air M2 under ₦850k, tell me when you find one" and get an email the moment a matching device is in stock at that price. That is worth paying for because it turns window-shoppers into a standing list of buyers with a budget, nudges each one at the moment they are most likely to buy, and frees staff from re-answering "anything new?" all day. I deliberately left out payment and ordering (no Paystack, no reservations): the job here is finding the device and telling the customer, and paying for it stays with Slot's existing sales process.

## Links

- Live agent (WhatsApp simulator): https://chat.tsglabs.dev/c/43LyxmmS87guCJtatuCpMyTr
- Live MCP server: https://tsg-chord-production.up.railway.app/mcp (admin at `/admin`; the base URL returns 404 by design)
- How to run it, skill and tool locations: [README.md](README.md)
- Deployment field notes: [docs/field-notes.md](docs/field-notes.md)
- Go-live note for the owner: [docs/go-live-note.md](docs/go-live-note.md)
- 3-minute recording: https://www.loom.com/share/abdc2699c54e4a46b3d7bc1ad8bb6cec

## What stopped me and what I'd build next

I left Paystack and ordering out on purpose, as above. The bigger block was alerts: I wanted them to arrive in WhatsApp, but a scheduled message can't reach the simulator, which TSG confirmed. I tried both routes Chord offers: the WHATSAPP route failed because the workspace has no WhatsApp connector, and the DIRECT_LINE route completed but never showed in the simulator (details in the field notes). So alerts go by email through Brevo, and the customer can ask the agent "any updates?" in chat at any time. With more time I'd connect a real stock feed instead of admin edits, send alerts in WhatsApp on a real connected number, move matching and email onto a proper task queue, and let a customer reserve and pay for a device straight from an alert.
