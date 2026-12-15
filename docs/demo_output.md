# Project 1 demonstration: Smart Restaurant AI assistant

Run on 2026-12-14 19:33 with model `deepseek-flash`. Every thread is a separate conversation (its own thread state); long-term memory is shared across threads through the LangGraph store.

Customer `CUST_001` agreed to preference memory.

## Scenario 1 · Normal request, approved (thread_001)


**[thread_001] Customer:** I love Indian food and prefer medium spicy dishes. Can you recommend a dinner?

```text
I'll remember your cuisine: Indian. I'll remember your spice level: medium. Since you enjoy medium-spicy Indian food, I've put together a dinner that fits perfectly. Start with the Paneer Tikka, chargrilled cottage cheese with a gentle medium kick, then move on to the Chicken Biryani, fragrant dum-cooked rice that's right at your spice level. To cool things down, the Mango Lassi is a chilled, creamy classic that pairs beautifully with both.

Proposed order:
  1 x Paneer Tikka  $12.99
  1 x Mango Lassi  $4.99
  1 x Chicken Biryani  $15.99
  Total incl. tax: $36.69
Shall I place this order? (y/n)
```
Path: `load_memory -> understand_request[recommend] -> update_memory -> menu_lookup[11 dishes] -> check_availability[valid] -> recommend[llm] -> price_order`  
Waiting for: `order_approval` · order status: `pending_approval`

- ✅ Menu tool returned candidate dishes
- ✅ Every candidate is Indian and at most medium spice
- ✅ Workflow paused for approval before ordering

**[thread_001] Customer:** y

```text
Order ORD-B66DB67A placed and sent to: bar, kitchen.
  1 x Paneer Tikka  $12.99
  1 x Mango Lassi  $4.99
  1 x Chicken Biryani  $15.99
  Subtotal $33.97 + tax $2.72 = $36.69
Starters and drinks come first, then mains, then desserts.

Would you like to order anything else, or are you all set?
```
Path: `load_memory -> understand_request[recommend] -> update_memory -> menu_lookup[11 dishes] -> check_availability[valid] -> recommend[llm] -> price_order -> human_approval[approve] -> submit_order`  
Waiting for: `None` · order status: `submitted`

- ✅ Approved order was submitted

*Long-term memory (after thread_001):*
```json
{
  "cuisine": {
    "value": "Indian",
    "set_in_thread": "thread_001",
    "previous_values": [],
    "why_kept": "Used to filter and rank recommendations on future visits."
  },
  "spice_level": {
    "value": "medium",
    "set_in_thread": "thread_001",
    "previous_values": [],
    "why_kept": "Used to avoid dishes that are too spicy or too mild."
  }
}
```
- ✅ Two memory records stored (cuisine, spice level)

## Scenario 2 · Later request in a NEW thread uses memory (thread_002)

The customer gives no preferences in this message: they must come from memory.

**[thread_002] Customer:** What do you recommend today?

```text
Since you enjoy medium-spicy Indian food, I'd start you with the Paneer Tikka, chargrilled in the tandoor and nicely spiced. For your main, the Chicken Biryani is our top-rated dish, fragrant and slow-cooked dum style. And to cool things down, a chilled Mango Lassi pairs perfectly with it.

Proposed order:
  1 x Paneer Tikka  $12.99
  1 x Mango Lassi  $4.99
  1 x Chicken Biryani  $15.99
  Total incl. tax: $36.69
Shall I place this order? (y/n)
```
Path: `load_memory -> understand_request[recommend] -> update_memory -> menu_lookup[11 dishes] -> check_availability[valid] -> recommend[llm] -> price_order`  
Waiting for: `order_approval` · order status: `pending_approval`

- ✅ New thread loaded the earlier records
- ✅ Recommendations follow the remembered preferences

Thread state is separate: thread_001 holds 4 messages, thread_002 holds 2.
- ✅ thread_002 does not contain thread_001's conversation

## Scenario 3a · Rejected approval (thread_002 continued)


**[thread_002] Customer:** n

```text
No problem, I have NOT placed the order. Other options: Gulab Jamun, Dal Makhani, Masala Chai. Tell me what you'd like instead.
```
Path: `load_memory -> understand_request[recommend] -> update_memory -> menu_lookup[11 dishes] -> check_availability[valid] -> recommend[llm] -> price_order -> human_approval[reject] -> handle_rejection`  
Waiting for: `None` · order status: `rejected`

- ✅ Rejected order was NOT submitted
Orders on the kitchen board before: 1, after: 1.

## Memory correction (thread_003) and its use in a new thread (thread_004)


**[thread_003] Customer:** I actually prefer mild food now.

```text
Updated your spice level from medium to mild. Would you like a recommendation?
```
Path: `load_memory -> understand_request[update_preferences] -> update_memory -> confirm_preferences`  
Waiting for: `None` · order status: `none`


*Long-term memory (after correction):*
```json
{
  "cuisine": {
    "value": "Indian",
    "set_in_thread": "thread_001",
    "previous_values": [],
    "why_kept": "Used to filter and rank recommendations on future visits."
  },
  "spice_level": {
    "value": "mild",
    "set_in_thread": "thread_003",
    "previous_values": [
      "medium"
    ],
    "why_kept": "Used to avoid dishes that are too spicy or too mild."
  }
}
```
- ✅ Spice level corrected from medium to mild, old value kept in history

**[thread_004] Customer:** Suggest something for dinner please

```text
Since you enjoy mild Indian food, I've put together a cozy dinner for you. Start with the crisp Vegetable Samosa with tamarind chutney, then move on to Dal Makhani, which is slow-cooked overnight with butter and cream for a rich, gentle flavor. To drink, the Mango Lassi is a chilled yogurt blend that pairs beautifully with the meal and cools the palate. Enjoy!

Proposed order:
  1 x Vegetable Samosa  $7.49
  1 x Mango Lassi  $4.99
  1 x Dal Makhani  $12.49
  Total incl. tax: $26.97
Shall I place this order? (y/n)
```
Path: `load_memory -> understand_request[recommend] -> update_memory -> menu_lookup[8 dishes] -> check_availability[valid] -> recommend[llm] -> price_order`  
Waiting for: `order_approval` · order status: `pending_approval`

- ✅ New thread uses the corrected value (all candidates mild)

**[thread_004] Customer:** n

```text
No problem, I have NOT placed the order. Other options: Gulab Jamun, Masala Chai, Kulfi. Tell me what you'd like instead.
```
Path: `load_memory -> understand_request[recommend] -> update_memory -> menu_lookup[8 dishes] -> check_availability[valid] -> recommend[llm] -> price_order -> human_approval[reject] -> handle_rejection`  
Waiting for: `None` · order status: `rejected`


## Scenario 3b · Changed condition: requested dish is sold out (thread_005)


**[thread_005] Customer:** I'd like Butter Chicken and 2 Mango Lassi

```text
Sorry, Butter Chicken is sold out tonight. Would you like Dal Makhani instead? (y/n)
(Or type 'Palak Paneer' if you prefer that.)
```
Path: `load_memory -> understand_request[order] -> update_memory -> menu_lookup[2 dishes] -> check_availability[invalid] -> find_alternatives[3 found] -> recommend[replacement]`  
Waiting for: `replacement` · order status: `none`

- ✅ Availability check routed to the alternative path
- ✅ Guest is asked before a replacement is added

**[thread_005] Customer:** y

```text
Added Dal Makhani in place of Butter Chicken.

Proposed order:
  2 x Mango Lassi  $9.98
  1 x Dal Makhani  $12.49
  Total incl. tax: $24.27
Shall I place this order? (y/n)
```
Path: `load_memory -> understand_request[order] -> update_memory -> menu_lookup[2 dishes] -> check_availability[invalid] -> find_alternatives[3 found] -> recommend[replacement] -> confirm_replacement[yes] -> price_order`  
Waiting for: `order_approval` · order status: `pending_approval`

- ✅ Sold-out dish never reaches the order

**[thread_005] Customer:** y

```text
Order ORD-78AA1F04 placed and sent to: bar, kitchen.
  2 x Mango Lassi  $9.98
  1 x Dal Makhani  $12.49
  Subtotal $22.47 + tax $1.80 = $24.27
Starters and drinks come first, then mains, then desserts.

Would you like to order anything else, or are you all set?
```
Path: `load_memory -> understand_request[order] -> update_memory -> menu_lookup[2 dishes] -> check_availability[invalid] -> find_alternatives[3 found] -> recommend[replacement] -> confirm_replacement[yes] -> price_order -> human_approval[approve] -> submit_order`  
Waiting for: `None` · order status: `submitted`


## Changed condition during approval: dish sells out while the guest decides (thread_006)


**[thread_006] Customer:** I'll have the Gulab Jamun

```text
Great choice!

Proposed order:
  1 x Gulab Jamun  $5.99
  Total incl. tax: $6.47
Shall I place this order? (y/n)
```
Path: `load_memory -> understand_request[order] -> update_memory -> menu_lookup[1 dishes] -> check_availability[valid] -> recommend[direct] -> price_order`  
Waiting for: `order_approval` · order status: `pending_approval`

_The kitchen marks Gulab Jamun as sold out before the guest answers._

**[thread_006] Customer:** y

```text
Sorry, Gulab Jamun sold out while you were deciding, so I did NOT place the order. Would you like something else?
```
Path: `load_memory -> understand_request[order] -> update_memory -> menu_lookup[1 dishes] -> check_availability[valid] -> recommend[direct] -> price_order -> human_approval[approve] -> submit_order[blocked]`  
Waiting for: `None` · order status: `cancelled`

- ✅ Stock re-checked at submission; order blocked

## Privacy · Risky information is never stored (thread_007)


**[thread_007] Customer:** I usually like Italian food. My card number is 4111 1111 1111 1111 and my phone is 312-555-0199.

```text
Updated your cuisine from Indian to Italian. For your privacy I did not store the personal details you shared (payment card, phone). Would you like a recommendation?
```
Path: `load_memory -> understand_request[update_preferences] -> update_memory -> confirm_preferences`  
Waiting for: `None` · order status: `none`


*Long-term memory (after thread_007):*
```json
{
  "cuisine": {
    "value": "Italian",
    "set_in_thread": "thread_007",
    "previous_values": [
      "Indian"
    ],
    "why_kept": "Used to filter and rank recommendations on future visits."
  },
  "spice_level": {
    "value": "mild",
    "set_in_thread": "thread_003",
    "previous_values": [
      "medium"
    ],
    "why_kept": "Used to avoid dishes that are too spicy or too mild."
  }
}
```
- ✅ No card number or phone number anywhere in long-term memory

## No consent · Preferences used for this visit only (CUST_002, thread_008)


**[thread_008] Customer:** I prefer vegan food

```text
I'll use that for this visit only, since memory is off for you. Would you like a recommendation?
```
Path: `load_memory -> understand_request[update_preferences] -> update_memory -> confirm_preferences`  
Waiting for: `None` · order status: `none`

- ✅ Nothing stored for a customer without consent

## Right to be forgotten (thread_009)


**[thread_009] Customer:** Please forget everything about me

```text
Done. I deleted 4 saved record(s) and turned memory off. I won't remember your preferences unless you opt in again.
```
Path: `load_memory -> understand_request[forget] -> forget_memory`  
Waiting for: `None` · order status: `none`

- ✅ All preference records deleted and memory switched off

## Summary of checks

| Requirement | Check | Result |
|---|---|---|
| Tool | Menu tool returned candidate dishes | ✅ pass |
| Tool | Every candidate is Indian and at most medium spice | ✅ pass |
| Approval | Workflow paused for approval before ordering | ✅ pass |
| Approval | Approved order was submitted | ✅ pass |
| Memory | Two memory records stored (cuisine, spice level) | ✅ pass |
| Memory | New thread loaded the earlier records | ✅ pass |
| Memory | Recommendations follow the remembered preferences | ✅ pass |
| State | thread_002 does not contain thread_001's conversation | ✅ pass |
| Approval | Rejected order was NOT submitted | ✅ pass |
| Memory | Spice level corrected from medium to mild, old value kept in history | ✅ pass |
| Memory | New thread uses the corrected value (all candidates mild) | ✅ pass |
| Routing | Availability check routed to the alternative path | ✅ pass |
| Approval | Guest is asked before a replacement is added | ✅ pass |
| Routing | Sold-out dish never reaches the order | ✅ pass |
| Routing | Stock re-checked at submission; order blocked | ✅ pass |
| Memory | No card number or phone number anywhere in long-term memory | ✅ pass |
| Memory | Nothing stored for a customer without consent | ✅ pass |
| Memory | All preference records deleted and memory switched off | ✅ pass |

**18 of 18 checks passed.**
