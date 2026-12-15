# Design decisions

Each entry records what was decided and why, so a reviewer can follow the reasoning.

## Agent and LLM

1. **One agent, deterministic tools.** The LLM understands requests and writes
   recommendations; menu search, availability, alternatives, prices, routing and order
   submission are plain code. *Why:* language needs an LLM, money and stock need certainty.
2. **The LLM never sees prices or computes the bill.** *Why:* a model can miscalculate
   or invent a price; a bill must be exact.
3. **JSON mode + Pydantic schemas + one retry, then a safe fallback.** *Why:* the
   workflow can trust the structure of every answer, and an outage never crashes a guest's visit.
4. **Model: `deepseek-flash`.** DeepSeek deprecated `deepseek-chat` in July 2026. The
   model name lives in `.env`, so it can change without touching code.
5. **Buttons skip the LLM.** "Browse menu" and "Bill" set the intent directly
   (`forced_intent`). *Why:* instant, free and impossible to misunderstand.

## Human in the loop

6. **Nothing is ordered without a "yes".** Every order pauses for y/n approval.
7. **A sold-out dish is never replaced silently.** The guest is asked "Would you like X
   instead? (y/n)", once per sold-out dish, and can name the second option instead.
   *Why:* an early version swapped dishes automatically and its message described two
   dishes while the order contained one. Saying "no" keeps the rest of the order.
8. **Stock is re-checked at submission.** A dish can sell out while the guest decides;
   the order is then blocked, not placed.
9. **Questions show only their answers.** While a y/n or online/cash question is open,
   the menu buttons are hidden. Buttons also change with the moment: the bill button
   only appears after an order, and "anything else, or are you all set?" follows each order.

## Memory

10. **Consent first, allow-listed fields, validated values, correction history.**
    See [`memory_policy.md`](memory_policy.md).
11. **Lasting preferences are separated from one-off request filters.** *Why:*
    "recommend an Indian dinner" tonight does not mean "always Indian".
12. **One rejection is not a long-term dislike.** It only applies for that visit.
13. **Memory is keyed by guest, not by table.** Different guests sit at the same table.

## Feedback

14. **Everyone can rate, not only happy guests.** An early idea was "photo and review
    if you enjoyed it, otherwise straight to the bill". That would collect only positive
    ratings (survivorship bias), push every dish towards five stars, and hide problems
    from the kitchen. Everyone gets the star screen; the photo is the optional extra.
15. **Only verified diners can rate**, once per order, and only dishes they ordered.
16. **Weighted scores.** A dish's score is `(5 × menu rating + sum of new stars) / (5 + number of new ratings)`,
    so one review cannot jump a dish to number one.
17. **Stars per dish, one comment at the end.** Asking for a comment on every dish was
    tiring. *Trade-off:* kitchen alerts show low averages without a per-dish reason;
    planned fix below.
18. **Feedback comes before the bill, and skipping is always one answer away.**
    Feedback never blocks payment.

## Scope

19. **Payment is simulated in Project 1** (online = test receipt, cash = waiter called).
    Payment is not part of the Project 1 rubric; real payments are planned below.
20. **In-memory storage for Project 1.** The brief states that a persistent database
    is not required yet.

## Planned features

### Per-dish spice selection (Project 2)

Guests choose how spicy each adjustable dish should be:

| Input | Meaning |
|---|---|
| `l` | low (mild) |
| `m` | medium |
| `h` | hot |
| Enter | keep the default |

- Asked only for dishes the kitchen can adjust; a new `spice_adjustable` field in
  `menu.json` marks them (drinks and desserts are never asked).
- Default = the guest's saved spice preference if any, otherwise the dish's normal level.
- Understood in words too: "make the biryani extra spicy" → `h` for that dish.
- Printed on the kitchen ticket ("Chicken Biryani · spice: LOW"); the price does not change.
- **Spice warning:** a guest who usually prefers mild and orders or chooses a hot dish
  gets "that's quite hot, still want it?" before approval.

### Payments (web version and Project 2)

- **On the guest's phone:** hosted checkout in Stripe test mode (card entry, Apple Pay / Google Pay).
- **At the table:** tap, insert or swipe needs a certified reader or a staff phone with
  Tap to Pay; the guest's browser cannot read a physical card. Priority: tap → insert →
  swipe (magnetic stripes are being phased out).
- **The provider's confirmation (webhook) marks an order paid**, not the guest's message.
  The graph pauses until the confirmation arrives, using the same interrupt pattern as approval.
- Card numbers never reach our server or the LLM. Also planned: declined cards and
  retries, split bills, tips, and the waiter confirming cash collection.

### Other

- An optional "tell us why" box that only opens for 1–2 star dish ratings.
- Multi-agent kitchen coordination with a staff screen; persistent storage.
