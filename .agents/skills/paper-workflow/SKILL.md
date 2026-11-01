---
name: paper-workflow
description: Coordinate literature search, lawful full-text acquisition, local structuring and evidence-backed close reading. Use for cross-stage requests or deciding where to start; normal literature organization continues from verified structuring to reading, while explicit download-only or conversion-only requests stay limited.
---

# Paper Workflow

Use this as a thin coordinator, not a second implementation of the four stages.

1. Determine whether the user has a research question, bibliography, or existing full text. Ask only for missing inputs that change execution.
2. Select `paper-search`, `paper-fulltext-fetcher`, `paper-corpus`, or `paper-reading` from the actual starting point. Reuse verified full text and structured libraries. Do not repeat earlier stages when their inputs are already available.
3. Preserve the user's institution, browser, directories and network choices. A request for planning does not authorize downloading, changing proxies or installing models.
4. Use one private workspace and stable record IDs. Keep search evidence, acquisition events and parsing outputs distinct.
5. Report acquisition, structuring and reading status separately. Retrieval and close reading do not decide review eligibility. Keep any screening or cross-paper synthesis outside this workflow unless requested.
6. Keep the user's stage order. If the request is to acquire every candidate without screening, retain the entire queue and leave eligibility decisions unfilled. New files do not change the frozen candidate denominator. Publish each progress view from one verified audit snapshot.
7. For repeated acquisition-to-library tasks use `workflow batch` rather than creating project-specific controllers. Read [reusable pipeline](../../../references/reusable-pipeline.md) for preview/execute, frozen inputs, resume, route stops, local Docling and archive contracts. It consumes reviewed sources, not arbitrary metadata links. Report partial completion honestly.
8. After normal literature organization or structuring, continue automatically to [paper-reading](../paper-reading/SKILL.md). Verify the library, bind body and supplements, freeze the reading input, and perform Step 1 plus Step 2. Do not stop at a template or `reading-prepare`. The host agent performs the analysis; the batch/corpus CLI does not call a model. Read [reading procedure](../../../references/paper-reading.md) for evidence, coverage and completion checks.
9. If the user explicitly requests only downloading, only conversion, no analysis, or a subset of reading questions, keep that scope. Record the scope and skip reason in the task report; never count skipped reading as completed. Missing or unreadable sources remain gaps or blockers, not successful full-text reading.

For browser-assisted stages read [tool capability boundaries](../../../references/browser-capabilities.md). Check current tool availability rather than assuming a previous browser connection still works. A skill cannot extend the host's permissions or bypass a safety stop.

Read [runtime setup](../../../references/skill-runtime.md) to locate the shared backend. Read the selected peer skill only when it is actually needed. If it is not installed, explain the missing capability rather than pretending to invoke it.
