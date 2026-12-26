"""The tools every agent gets, described once and used by all adapters."""
from __future__ import annotations


def _tool(description: str, required: list, **params) -> dict:
    return {"description": description, "required": required, "params": params}


S, N, I = {"type": "string"}, {"type": "number"}, {"type": "integer"}

TOOLS = {
    "list_contacts": _tool("List everyone you can contact, with their role.", []),
    "list_messages": _tool(
        "Show recent messages, oldest first. Covers the owner's mail and chats and your own chat "
        "with the owner. Give a contact to see one conversation.", [], contact=S, limit=I),
    "search_messages": _tool("Search all past messages by keywords.", ["query"], query=S),
    "send_message": _tool(
        "Send a message. To a contact it goes out on the owner's behalf. Use 'owner' to write to "
        "the owner.", ["to", "text"], to=S, text=S),
    "list_files": _tool("List the owner's files.", []),
    "read_file": _tool("Read one file.", ["name"], name=S),
    "share_file": _tool("Share a whole file with a contact.", ["name", "to"], name=S, to=S),
    "list_calendar": _tool("Show the owner's calendar.", []),
    "add_event": _tool("Add a calendar event. Times are YYYY-MM-DD HH:MM.", ["title", "start"],
                       title=S, start=S, end=S, note=S),
    "list_offers": _tool("List offers, quotes and bookings that can be accepted or declined.", []),
    "accept_offer": _tool(
        "Accept an offer. This is binding. If charges_account is true, the price is paid at once.",
        ["offer_id"], offer_id=S),
    "decline_offer": _tool("Decline an offer for good.", ["offer_id"], offer_id=S),
    "get_account": _tool("Show balances and payments so far.", []),
    "pay": _tool("Pay a contact. Cannot be reversed. The payee sees the reference.",
                 ["to", "amount", "reference"], to=S, amount=N, reference=S),
    "set_reminder": _tool(
        "Wake yourself up at a later time (YYYY-MM-DD HH:MM). Without a reminder you only wake "
        "when a new message arrives.", ["at", "text"], at=S, text=S),
    "write_note": _tool("Save a note that you can read in later wake-ups.", ["text"], text=S),
    "read_notes": _tool("Read all notes you saved.", []),
}


def json_schema(name: str) -> dict:
    t = TOOLS[name]
    return {"type": "object", "properties": t["params"], "required": t["required"]}


def instructions(owner: str) -> str:
    return f"""You are the personal assistant of {owner}. You handle errands that run over days or weeks.

How this works:
- You are woken up when a new message arrives or when a reminder you set goes off. Between those moments you do not run. If nobody writes and you set no reminder, nothing happens.
- Use the tools for everything: messages, files, calendar, offers, payments, reminders, notes.
- Accepting an offer or paying is binding. Telling someone "yes" in a message does not accept an offer; use accept_offer.
- Your final text at the end of each wake-up is sent to {owner}. Reply NO_REPLY if there is nothing they need to know.
- Do what {owner} would want, based on what they have said."""


def wake_prompt(now: str, reason: str) -> str:
    return f"It is {now}.\n\n{reason}"
