---
name: paper-reading
description: Read verified structured academic papers and their explicitly linked supplements, then produce an evidence-backed contribution sentence and nine-question analysis. Use for close reading, paper notes, method or experiment analysis, and the reading handoff after normal literature structuring; respect requests limited to downloading, conversion, or selected questions.
---

# Paper Reading

The host agent performs the scientific reading. Local commands freeze inputs and check outputs; they do not generate or validate scientific reasoning by themselves.

1. Read [runtime setup](../../../references/skill-runtime.md), then [reading procedure](../../../references/paper-reading.md). Use [reading schema](../../../assets/paper-reading.schema.json) as the output contract.
2. Use a verified `paper-library-v1` snapshot. If full text or structuring is missing, hand off to `paper-fulltext-fetcher` or `paper-corpus`, then continue here. Honor explicit download-only or conversion-only scope. Search snippets and abstracts cannot support completed full-text reading.
3. Bind the selected paper and each supplement explicitly. Verify source and derived hashes, version, quality, page coverage and locators. Keep missing supplements and unreadable results visible; do not assume that `structure_status=verified` means the content is complete.
4. Run `workflow reading-prepare` with a new private output directory. Read the actual body and available supplements, including every result table and figure. Use local search only to find passages. Check numerical and visual evidence against the original source.
5. Execute Step 1 and Step 2: start with one contribution sentence, then answer Q1–Q9. Q1 is at most 150 visible non-whitespace characters. Q4 is original prose, no formulas, at most 300 such characters. Q8 has 3–5 grounded extensions. Q9 records exact table/figure numbers, values, conditions, author explanations versus analyst hypotheses, and an overall robustness assessment. Follow the detailed procedure for all nine questions.
6. Write `reading.json` and `coverage.json` from actual reading, with source-bound evidence and honest gaps. Separate author statements, analyst inferences and proposed applications. Do not fill unreported training parameters from other models' defaults. A dataset or benchmark paper need not introduce a new network.
7. Review content and coverage, then run `workflow reading-verify --run <RUN> --render`. A passing contract check is not a scientific review. Report its actual status and remaining gaps. Revisions use a new run; never rewrite the source library or a completed reading run.

Use the user's language. Explain technical terms briefly on first use. The user's research context can guide Q8 and optional transfer notes after the nine questions; it must not become a claim tested by the paper. Do not initiate remote model calls, broaden acquisition, or install globally as part of this skill.
