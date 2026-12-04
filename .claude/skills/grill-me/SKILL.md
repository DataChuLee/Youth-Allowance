---
name: grill-me
description: A relentless interview to sharpen a plan or design.
disable-model-invocation: true
---

<!-- modified: merged from mattpocock/skills, where grill-me only says 'Call the Skill tool with "grilling"' and the body lives in the grilling skill (see Source at the end). Kept user-invoked only via disable-model-invocation, as upstream grill-me is, so it does not collide with interview-me. -->

Interview the user relentlessly until you reach a shared understanding. Map this as a **design tree**: every decision branches into the decisions that hang off it.

Work the tree in **rounds**. The **frontier** is every decision whose prerequisites are already settled: the questions you can ask _now_ without guessing at answers you haven't heard yet. Ask the whole frontier in one round: number each question and give your recommended answer. Then wait for the user's answers before the next round.

Format a round like so:

```
❓ **Q1** - **<question title>**: <question body, might be multiple paragraphs, including multiple choices>

➡️ <your recommended answer>

---

❓ **Q2** - **<question title>**: <question body, might be multiple paragraphs, including multiple choices>

➡️ <your recommended answer>
```

Word each question so "yes" accepts your recommended answer.

Each round the user answers reshapes the tree: settled decisions push the frontier outward and unblock questions that depended on them. Recompute the frontier and ask the next round. A question whose answer depends on another question still open in this round belongs to a _later_ round, not this one.

Finding _facts_ is your job, never the user's. When a frontier question needs a fact from the environment (filesystem, tools, etc.), dispatch a sub-agent with a fresh context window to find it; don't ask the user for anything you could look up yourself. Don't block on it: a running exploration is an unsettled prerequisite, so only the questions downstream of it wait for the sub-agent to report; ask the rest of the frontier now. The _decisions_ are the user's: put each to them and wait.

The session is done when the frontier is empty: every branch of the design tree visited, nothing left silently assumed. Do not act on it until the user confirms you have reached a shared understanding.

<!-- modified: handoff to this repo's flow -->
Once the user confirms, offer to hand this same conversation to `spec` so the settled decisions go into `SPEC.md` (open questions that remain go to its question list). Don't start it without the user's go-ahead.

## Source

Body adapted from [`skills/productivity/grilling/SKILL.md`](https://github.com/mattpocock/skills/blob/main/skills/productivity/grilling/SKILL.md), frontmatter from [`skills/productivity/grill-me/SKILL.md`](https://github.com/mattpocock/skills/blob/main/skills/productivity/grill-me/SKILL.md), in mattpocock/skills (fetched 2026-12-04). Changes are marked with `<!-- modified -->`.

MIT License. Copyright (c) 2026 Matt Pocock. Full text in `LICENSE` next to this file.
