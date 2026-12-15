# 🍽️ Smart Restaurant AI: QR table-ordering assistant

A guest scans the QR code on their table and orders by chatting with an AI waiter.
The assistant recommends dishes from the real menu, **asks before it does anything**,
remembers the guest's tastes for next time (with consent), collects dish ratings
before the bill, and uses those ratings to recommend better dishes to the next guest.

Built with **LangGraph** and **DeepSeek** as Project 1 (memory-enabled agent) of an
Agentic AI course, and designed to grow into a multi-agent restaurant platform.

---

## What it does

```
Scan QR ─► Welcome: top dishes from guest ratings (+ personal picks for returning guests)
       ─► Browse the menu, or chat: "I love Indian food, medium spicy. Recommend dinner?"
       ─► Proposed order with prices ─► guest approves (y/n)
       ─► Sold-out dish? "Would you like Dal Makhani instead? (y/n)"
       ─► Order sent to kitchen / bar / dessert stations in serving order
       ─► "Anything else, or are you all set?"
       ─► ⭐ Rate each dish + overall (or skip) ─► 🧾 bill ─► pay online or cash
       ─► Ratings update tonight's top dishes for the next guest
```

## Highlights

| Capability | How it works |
|---|---|
| **LLM-powered agent** | DeepSeek (`deepseek-flash`) understands requests and writes recommendations, in JSON mode with Pydantic validation and an automatic retry |
| **Grounded in a real tool** | The menu tool is the only source of dishes, prices and availability. Invented dish IDs are dropped; **the LLM never calculates the bill** |
| **Stateful LangGraph workflow** | 21 nodes, 8 routing functions, 4 human-in-the-loop pause points |
| **Human approval** | Nothing is ordered, replaced or paid without the guest's answer |
| **Thread state + cross-thread memory** | Each visit has its own conversation state; tastes are remembered across visits in a LangGraph store |
| **Memory you can trust** | Consent first, allow-listed fields only, correction history, card and phone numbers never stored, "forget me" |
| **Feedback loop** | Verified per-dish ratings with weighted scoring feed the welcome screen and recommendations |
| **Safe by default** | If DeepSeek is unavailable, the guest gets a polite retry message instead of a crash; stock is re-checked at the moment of ordering |

## Demo

A full run with the real model, with every reply, the node path for each turn, memory
snapshots, and **18 of 18 automated checks passing**:
➡️ [`docs/demo_output.md`](docs/demo_output.md)

```text
[thread_002] Customer: What do you recommend today?
Assistant: Since you enjoy medium-spicy Indian food, I'd start you with the Paneer Tikka...
Path: load_memory -> understand_request[recommend] -> update_memory -> menu_lookup[11 dishes]
      -> check_availability[valid] -> recommend[llm] -> price_order
```

## Architecture

```mermaid
flowchart LR
    G[Guest] -->|message or button| A[RestaurantAgent]
    A --> W[LangGraph workflow]
    W -->|understand / recommend| L[DeepSeek LLM]
    W -->|search, availability, bill| M[Menu tool]
    W -->|read / write tastes| S[(Long-term memory<br/>InMemoryStore)]
    W -->|per-visit state| C[(Checkpointer<br/>InMemorySaver)]
    W -->|orders, tickets| O[Order board]
    W -->|ratings| F[Feedback tool]
    F -->|live ratings| M
```

Details: [`docs/architecture.md`](docs/architecture.md) · design reasons:
[`docs/decisions.md`](docs/decisions.md) · memory rules:
[`docs/memory_policy.md`](docs/memory_policy.md) · generated graph: [`docs/graph.mmd`](docs/graph.mmd)

## Tech stack

Python 3.12 · LangGraph 1.3 · LangChain + `langchain-deepseek` · DeepSeek API ·
Pydantic 2 · pytest

## Getting started (macOS)

```bash
git clone https://github.com/Vemuri25/smart-restaurant-ai.git
cd smart-restaurant-ai
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # then put your DeepSeek API key in .env
python scripts/check_deepseek.py
```

Get an API key at [platform.deepseek.com](https://platform.deepseek.com). The `.env`
file is git-ignored and never committed.

## Running

| Command | What it does |
|---|---|
| `python -m app.main --customer CUST_001 --table 12` | Interactive table experience in the terminal |
| `python scripts/run_demo.py` | Runs every Project 1 scenario with DeepSeek and writes `docs/demo_output.md` |
| `pytest -q` | 93 tests (no API key needed: a scripted fake LLM is used) |
| `python scripts/try_feedback.py` | Simulates an evening of ratings changing the top dishes |
| `python scripts/export_graph.py` | Regenerates `docs/graph.mmd` from the compiled graph |

### Chat controls

The buttons change with the moment, so the guest only sees what makes sense:

| Moment | Shown |
|---|---|
| Before ordering | `[1] Browse menu  [2] Top dishes  [3] Call waiter` |
| After ordering | `[1] Order more  [2] Top dishes  [3] Call waiter  [4] I'm done, bill please  [5] That's all for now` |
| Order proposed | `Type: y (place the order) or n (change it)` |
| Sold-out replacement | `Type: y (yes, add it) or n (no thanks)` |
| Paying | `Type: online or cash` |

Other commands: `/new` (new visit, memory kept), `/memory`, `/consent on|off`,
`/soldout M001`, `/restock M001`, `/trace`, and `exit`.

## Project structure

```
app/
├── agent.py             RestaurantAgent: graph + thread state + memory, used by every interface
├── main.py              terminal chat (the QR table screen)
├── memory.py            cross-thread memory: consent, validation, history, privacy filter
├── presenters.py        welcome, menu and bill screens (no LLM)
├── agents/
│   ├── llm.py           DeepSeek client, JSON mode, Pydantic schemas, retry
│   └── prompts.py       prompt templates
├── tools/
│   ├── menu_tool.py     menu search, availability, validation, billing
│   ├── feedback_tool.py verified ratings, weighted scores, top dishes, kitchen alerts
│   └── order_board.py   station tickets in serving order, payment status
└── workflows/
    ├── state.py         thread-specific state
    ├── nodes.py         ordering nodes and routing
    ├── session_nodes.py browsing, replacements, feedback, bill, payment
    └── graph.py         LangGraph wiring
data/menu.json           22 dishes (Butter Chicken is sold out on purpose, for the demo)
scripts/                 demo, connection check, graph export, experiments
tests/                   93 tests with a scripted fake LLM
docs/                    architecture, decisions, memory policy, rubric mapping, demo evidence
```

## Course context

Project 1 brief: *build one working LLM-powered workflow that solves a defined user task
and uses memory across separate interactions.* Every grading criterion is mapped to code
and evidence in [`docs/rubric_mapping.md`](docs/rubric_mapping.md).

## Roadmap

- **Web version:** QR landing page, menu cards, star ratings, photo upload, Stripe test-mode checkout, deployment
- **Project 2:** multi-agent kitchen (order, kitchen, beverage and dessert agents), staff screen, **per-dish spice selection (`l` / `m` / `h`)**, card payments at the table, split bills, persistent storage
- **Final project:** demand forecasting, inventory alerts, feedback analytics dashboard
