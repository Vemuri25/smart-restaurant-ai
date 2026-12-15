# Memory policy

The assistant has two kinds of memory. **Thread state** belongs to one visit and is
never shared. **Long-term memory** belongs to one guest and is shared across their
visits, but only under the rules below.

## What is kept, and why

| Record | Example | Why it is kept |
|---|---|---|
| `consent` | `{"memory_consent": true}` | Nothing else is stored without it |
| `cuisine` | `Indian` | Filter and rank recommendations on future visits |
| `spice_level` | `medium` | Avoid dishes that are too spicy or too mild |
| `dietary` | `vegetarian` | Only recommend dishes that fit the guest's diet |
| `orders/<id>` | `["Chicken Biryani", "Mango Lassi"]` | Lets the guest re-order favourites; **dish names only**, no prices or payment data |

Every preference record stores its value, a `why_kept` reason, the thread it came from,
when it was updated, and up to five previous values.

## Lasting preferences versus one-off requests

"**I love** Indian food" is a lasting fact about the guest, so it is saved (with consent).
"Recommend **an Indian dinner**" is a filter for this request only, so it is **not** saved.
The LLM is told this difference explicitly, and only three fields (`cuisine`,
`spice_level`, `dietary`) can ever be written: any other field is rejected by code.

## Corrections

"I actually prefer mild food now" replaces `spice_level: medium` with `mild`. The old
value moves into `history` with the time and the thread it came from, so the change is
auditable, but only the current value is used. The next visit uses `mild` immediately.
Values are validated (cuisine must be on the menu; spice must be mild, medium or hot)
and common phrasings are normalised ("spicy" → `hot`, "veg" → `vegetarian`).

## What is never stored

| Category | Detected by | What happens |
|---|---|---|
| Payment card numbers, CVV/CVC | Pattern | Discarded; the guest is told it was not stored |
| Phone numbers, email addresses | Pattern | Discarded; the guest is told |
| Health information (allergies, diabetes, pregnancy, medication, celiac) | Keywords | Not stored long-term: allergies are safety-critical and belong with staff, not in a recommender's memory |
| Passwords, PINs | Keywords | Discarded |
| Any field outside the allow-list (e.g. `home_address`) | Allow-list | Rejected |
| Invalid values (cuisine "Martian", spice "nuclear") | Validation | Rejected |
| The conversation itself | By design | Stays in thread state only |

## Weak signals are not memories

A single "no" to a recommendation is **not** saved as a long-term dislike, because one
rejection says little about a guest's taste. Rejected dishes are only excluded for the
rest of that visit (thread state).

## Consent and deletion

- Guests are asked at the start: *"May we remember your food preferences for your next visit?"*
- Without consent, preferences stated in a visit are **used for that visit only** and nothing is written.
- "Forget everything about me" deletes all preference and order records and turns consent off.

## Feedback is restaurant data, not personal memory

Dish ratings are stored per dish, separately from guest profiles. They are only
accepted for dishes in the guest's own submitted order (one feedback per order), and
phone numbers, emails and card numbers typed into comments are replaced with `[removed]`.

## Storage lifetime

Project 1 uses LangGraph's `InMemoryStore` and `InMemorySaver`, which last as long as
the program runs. The brief does not require a persistent database yet; switching to a
persistent store is a change in `app/agent.py` only.

Evidence for every rule: `tests/test_memory.py` and the privacy, no-consent and
forget sections of [`demo_output.md`](demo_output.md).
