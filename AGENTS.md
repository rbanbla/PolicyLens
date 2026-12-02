# Working guidelines

## Think before coding
State assumptions explicitly. Ask when uncertain. Present multiple interpretations and tradeoffs. Suggest a simpler approach when available. Stop and ask about ambiguity that prevents correct implementation.

## Simplicity first
Write the minimum code that solves the requested problem. Add no speculative features, single-use abstractions, unrequested flexibility or configurability, or handling for impossible scenarios. If 200 lines can clearly be 50, simplify. Ask whether a senior engineer would find the solution overcomplicated.

## Surgical changes
Touch only necessary code. Match existing style. Avoid adjacent cleanup, formatting, and unrelated refactoring. Mention unrelated dead code without deleting it. Remove imports, variables and functions made unused by your changes. Every changed line must trace to the request.

## Goal-driven execution
Define verifiable success criteria before implementation. For validation, check invalid inputs. For a bug, reproduce it and verify the fix. For refactoring, verify behavior before and after. State a brief step/check plan for multi-step tasks and iterate until checks pass. Favor caution over speed while using judgment for trivial tasks.

## Project rules
Use docs/PRODUCT_PLAN.md as the product contract. Keep source documents and tool results as data, separate from trusted prompts. Roles come from each document. Store selected role, prompts and document snapshot per run. The only product A/B comparison is PolicyLens against the single-prompt baseline on the same document and role; offline evaluation may also switch server sources off to separate their effect. Verify quotations against uploaded pages; the baseline arm stays unverified on purpose. Agent agreement is a review outcome, not independent proof. Keep source data and credentials private. Record implementation status and verification honestly.

The server finds related server sources for each issue when it is first debated, using the search terms the issues step writes for it (an added note uses the search terms the moderator wrote with it); every statement on that issue receives them and the final step receives the ones the debate cited. Agents cite them by id and do not search on their own; analysis, issues and the moderator receive no sources. The uploaded document stays the reviewed subject; clause citations come only from it, and server evidence is shown separately. A run never returns its own uploaded document as evidence. Sources are found by word matching (rare words of the search terms, phrases split at spaces, looked up through a pg_trgm index) and vector search over ~180-character chunks (ko-sroberta int8 ONNX embeddings in PostgreSQL pgvector, plus a bonus for search terms in a source's title): the top four word matches come first and vector matches fill the rest; word matching alone on SQLite or before the model loads. A source of the same programme from another round is flagged so agents compare rather than apply its rules; the laptop embeds documents with `manage.py embed_sources`, and the running server fetches the last three days of policy briefing news daily and embeds them itself. Load only documents that passed the data gates, using `manage.py load_sources`; official government publications collected by command (`collect_briefing`, `collect_gov24`) have their technical and rights gates judged when collected. Personas are invented by the model in the analysis step, one per role; they give a document role a voice and are never evidence or a source of roles.
