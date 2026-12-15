# Rubric mapping: where each Project 1 requirement is met

Evidence: **93 automated tests** (`pytest -q`) and **18 of 18 checks** in a real
DeepSeek run ([`demo_output.md`](demo_output.md)).

| Criterion (points) | Requirement | Where in the code | Evidence |
|---|---|---|---|
| **Problem definition and workflow design (15)** | Defined user task | [`architecture.md`](architecture.md) §1 | Problem, user, input, output, success criteria |
| | Workflow design | [`architecture.md`](architecture.md) §2, `app/workflows/graph.py` | Diagram, 21 nodes, 8 routing functions; [`graph.mmd`](graph.mmd) exported from the compiled graph |
| **LLM and tool/information-source integration (20)** | LLM-powered agent | `app/agents/llm.py` (DeepSeek, JSON mode, Pydantic, retry); `understand_request`, `recommend` | `tests/test_llm.py`; every DeepSeek reply in the demo |
| | Meaningful tool step | `app/tools/menu_tool.py` → `menu_lookup` node | Demo: "Menu tool returned candidate dishes" ✅ |
| | Answers grounded in the tool | Dish-ID check in `recommend`; prices only from `price_order` | `test_invented_dish_ids_from_the_llm_are_dropped`, `test_recommend_parses_and_sends_only_candidates` |
| **State, routing and human approval (20)** | Stateful workflow, ≥3 nodes | `app/workflows/state.py`, `graph.py` | `test_graph_has_the_expected_nodes` |
| | Conditional route | 8 routing functions in `nodes.py` / `session_nodes.py` | Demo scenario 3b: `check_availability[invalid] -> find_alternatives`; `test_no_match_relaxes_filters_but_never_dietary` |
| | Human approval / rejection | `human_approval` and `confirm_replacement` use `interrupt()`; resumed with `Command(resume=...)` | `test_recommendation_pauses_for_approval`, `test_unavailable_dish_asks_before_replacing` |
| | What happens on rejection | `handle_rejection`: nothing submitted, dishes excluded for the visit | Demo 3a: orders before 1, after 1 ✅; `test_rejection_does_not_submit` |
| **Cross-thread memory, retrieval and correction (25)** | Thread-specific state | `InMemorySaver` keyed by `thread_id` | Demo: thread_001 holds 4 messages, thread_002 holds 2 ✅; `test_rejected_dishes_are_excluded_in_the_same_thread_only` |
| | Cross-thread user memory | `app/memory.py` on `InMemoryStore`, read with `get_store()` | `test_memory_is_shared_across_threads`, `test_new_thread_uses_saved_preferences` |
| | ≥2 records stored and retrieved | `cuisine`, `spice_level` (+ `dietary`, order history) | Demo scenario 1 memory snapshot ✅; scenario 2 ✅ |
| | Update or correction | `MemoryManager.apply_updates` with history | Demo thread_003/004 ✅; `test_correction_is_used_in_the_next_thread` |
| | Why kept; irrelevant or risky information | `why_kept` on every record; allow-list; sensitive filter; consent; forget | [`memory_policy.md`](memory_policy.md); demo privacy, no-consent and forget sections ✅; `test_sensitive_details_are_detected_and_never_stored` |
| **Scenario tests and working demonstration (10)** | Normal request | Scenario 1 | [`demo_output.md`](demo_output.md); `tests/test_workflow.py` |
| | Later request using memory | Scenario 2 | Demo ✅ |
| | Changed condition or rejected approval | Scenarios 3a, 3b, and sold out during approval | Demo ✅ |
| **Documentation and code quality (10)** | README, setup, structure | [`README.md`](../README.md) | Fresh-clone setup steps |
| | Code quality | Typed modules, one responsibility per file, menu validation with clear errors | 93 tests across 6 test files |
