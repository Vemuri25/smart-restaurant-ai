# Architecture

## 1. Problem definition

**Problem.** In a busy restaurant, guests wait for a menu, a recommendation, the order,
and finally the bill. Returning guests repeat their tastes every visit, new guests don't
know what is good, and kitchens learn about a bad dish only from complaints.

**User.** A restaurant guest at a table, identified by a guest profile ID (never by the
table number, because different guests sit at the same table).

**Task.** Help the guest discover and order food that suits them, with the guest
approving every decision, and remember useful preferences across separate visits.

| | |
|---|---|
| **Input** | Free-text messages ("something mild and vegetarian?") or buttons; y/n answers to the agent's questions; star ratings; payment choice |
| **Output** | Grounded recommendations, a priced order proposal, an approved order split into kitchen/bar/dessert tickets in serving order, a bill, and updated dish ratings |
| **Success** | Recommendations only contain real, available dishes that match the guest's stated or remembered tastes; nothing is ordered without a "yes"; a new visit uses earlier preferences; corrections take effect immediately; sensitive data is never stored |

## 2. Workflow

One LLM-powered agent runs one stateful LangGraph workflow. Every customer message
starts at `load_memory` and ends either at a reply node or at a pause that waits for
the customer.

```mermaid
flowchart TD
    S([Customer message or button]) --> LM[load_memory]
    LM --> UR["understand_request<br/>(LLM, skipped for buttons)"]
    UR -->|forget| FM[forget_memory]
    UR -->|otherwise| UM[update_memory]
    UM -->|preferences only| CP[confirm_preferences]
    UM -->|small talk / unclear| GR[general_reply]
    UM -->|browse| SM[show_menu]
    UM -->|recommend / order| ML["menu_lookup (TOOL)"]
    UM -->|bill| CF{{"collect_feedback ⏸"}}
    ML --> CA{check_availability}
    CA -->|valid| RC["recommend<br/>(LLM, or code for direct orders)"]
    CA -->|sold out / no match| FA[find_alternatives]
    FA -->|found| RC
    FA -->|nothing| AC[ask_clarification]
    RC -->|sold-out dish| CR{{"confirm_replacement ⏸ y/n"}}
    RC -->|order ready| PO["price_order (code)"]
    CR -->|another sold-out dish| CR
    CR -->|order ready| PO
    CR -->|nothing left| NO[nothing_to_order]
    PO --> HA{{"human_approval ⏸ y/n"}}
    HA -->|y| SO["submit_order<br/>(re-checks stock)"]
    HA -->|n| HR[handle_rejection]
    CF --> BI[billing]
    BI -->|amount due| PA{{"payment ⏸ online/cash"}}
    PA -->|unclear| PA
```

⏸ = the graph pauses with LangGraph `interrupt()` and resumes with `Command(resume=...)`
when the guest answers. The exact compiled graph is exported to [`graph.mmd`](graph.mmd).

### Nodes (21)

| Node | Does | LLM? |
|---|---|---|
| `load_memory` | Loads consent and saved preferences from the store; resets per-turn fields | No |
| `understand_request` | Intent, lasting preferences, request-only filters, requested dishes | **Yes** (skipped when a button sets the intent) |
| `update_memory` | Validates and saves or corrects preferences; reports anything discarded | No |
| `menu_lookup` | Searches the menu tool with remembered + stated + request filters | No (tool) |
| `check_availability` | Requested dish sold out? No match at all? | No |
| `find_alternatives` | Similar dishes for each sold-out dish, or relaxes filters (never dietary) | No |
| `recommend` | Picks dishes and explains them; direct orders and replacements are handled by code | **Yes** |
| `confirm_replacement` | ⏸ "Would you like X instead? (y/n)", once per sold-out dish | No |
| `price_order` | Itemised bill in serving order, tax, total | No |
| `human_approval` | ⏸ "Shall I place this order? (y/n)" | No |
| `submit_order` | Re-checks stock, sends station tickets, records the order in memory and feedback | No |
| `handle_rejection` | Places nothing; excludes those dishes for the rest of this visit | No |
| `show_menu` | Full menu or one course, sold-out dishes marked | No |
| `collect_feedback` | ⏸ Stars per dish + overall, one comment, optional photo, or skip | No |
| `billing` | Bill for this visit's unpaid orders | No |
| `payment` | ⏸ online or cash; marks orders paid | No |
| `confirm_preferences`, `general_reply`, `ask_clarification`, `forget_memory`, `nothing_to_order` | Reply-only end points | No |

### Conditional routes (8 routing functions)

| Function | Decides |
|---|---|
| `route_after_understanding` | Forget request vs. everything else |
| `route_after_memory` | Preferences only / small talk / browse / recommend or order / bill |
| `route_after_validation` | All available → recommend; sold out or no match → alternatives |
| `route_after_alternatives` | Alternatives found → recommend; none → ask to clarify |
| `route_after_recommend` | Replacement question / price the order / nothing left (used after `recommend` and after each replacement answer) |
| `route_after_approval` | y → submit; n → rejection |
| `route_after_billing` | Amount due → payment; nothing due → end |
| `route_after_payment` | Paid → end; unclear answer → ask again |

## 3. What the LLM does and what code does

| Responsibility | Owner | Why |
|---|---|---|
| Understanding free text | LLM (JSON mode → Pydantic schema, one retry) | Language is messy |
| Writing a friendly recommendation | LLM | Personal tone, explains why |
| Mapping dish names to menu IDs | Code | Rejects dishes that are not on the menu |
| Searching, availability, alternatives | Code (menu tool) | Single source of truth |
| Checking the LLM's chosen dish IDs | Code | Invented dishes are dropped |
| Prices, tax, totals | Code | An LLM must never compute a bill |
| Approving, replacing, paying | **The guest** (interrupts) | Human in the loop |
| Submitting orders and station tickets | Code | Reliable side effects |

If DeepSeek fails twice (timeout or invalid JSON), `understand_request` returns a polite
"could you say that another way?" and `recommend` falls back to the best-rated balanced
pick, so the guest is never left with an error.

## 4. State and memory

| Layer | LangGraph component | Key | Lifetime | Holds |
|---|---|---|---|---|
| **Thread state** | `StateGraph(RestaurantState)` + `InMemorySaver` checkpointer | `thread_id` (one visit) | One conversation | Messages, intent, candidates, proposed order, approval, dishes rejected this visit, this visit's orders, feedback and payment status |
| **Long-term memory** | `InMemoryStore`, read inside nodes with `get_store()` | `customer_id` | Across all visits | Consent, cuisine, spice level, dietary preference (with history), order history (dish names only) |
| **Restaurant data** | Same store, separate namespaces | dish / order | Across all guests | Verified ratings, overall experience, feedback status |

Both IDs travel in `config["configurable"]`. A new `thread_id` gives a clean
conversation but the same long-term memory, which is exactly what the "later request"
scenario demonstrates. Memory rules are in [`memory_policy.md`](memory_policy.md).

## 5. Components

| File | Role |
|---|---|
| `app/agent.py` | `RestaurantAgent`: builds the graph and owns the checkpointer and store; `chat()` routes answers to whichever question is open |
| `app/workflows/` | State, nodes, routing and graph wiring |
| `app/agents/llm.py`, `prompts.py` | DeepSeek client, schemas, prompts |
| `app/tools/menu_tool.py` | Menu loading with validation, search, live availability and ratings, billing |
| `app/tools/feedback_tool.py` | Verified ratings, weighted scores, top dishes, kitchen alerts |
| `app/tools/order_board.py` | Station tickets in serving order (starters and drinks → mains → desserts), payment status |
| `app/memory.py` | Long-term memory with consent, validation, history and privacy filter |
| `app/presenters.py`, `app/main.py` | Screens and the terminal interface |
