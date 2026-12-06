# SwarmIt: two-page summary

Team T41, UC09 Agent Swarm Marketplace. Details and evidence for every figure: [`README.md`](../README.md).

## What it does
An investigator types one plain-language question about a vendor incident. An orchestrator turns it into the
capabilities needed, and a marketplace hires the best-scoring agent for each one, recording why every other
candidate lost. The agents run in sandboxed processes and reach data only through a gateway. Each result is
graded by code, and a failing agent is upgraded only with a person's approval or swapped for another. The
answer is a report in which every finding cites its evidence and contradictions and gaps are listed. A
reviewer approves it, rejects it, or asks for more; the swarm then dissolves and all data access is revoked.
Every step is recorded in a hash-chained, signed audit trail.

## Business value
- **One question instead of a manual trawl.** In our synthetic case the answer to "what is our exposure from
  Cobalt's breach?" is spread over 1,956 records in 13 sources, with false leads. Demo 1 assembles a 9-agent
  swarm and returns one report of 33 cited findings.
- **Findings a reviewer can trust.**
  - Against the evaluation answer key, demo 1 finds both planted contradictions and invents none.
  - It gets 3 of 3 exposure hypotheses right and all 4 expected policy findings.
  - It reports the missing regulatory capability as a gap instead of guessing.
- **Consistent and explainable.** The same question gives the same swarm and the same decision hash, and every
  selection shows why the other candidates were rejected.
- **Control by design.**
  - A person approves every upgrade, any access to restricted data, and the final report.
  - The requester cannot approve their own report.
  - An agent that grabs restricted data loses most of its trust (score 92 to 19) and is quarantined until a
    person reinstates it.
- **Runs without the internet.** Recorded model answers replay with no API key; without them, the
  deterministic levels still answer.

## Measured results (synthetic data, laptop)
- Every demo finishes in about 2 to 3 seconds of machine time, approvals scripted.
- 499 automated tests pass offline.
- Demos 1 to 4 meet the scenario expectations in `eval/expected_outcomes.yaml` (README, Test results).
- With a live Groq model (`llama-3.3-70b-versatile`), demos 1, 3 and 4 give the same hashes. In demo 2 the L3
  contract reading failed and the run ended with 2 of 4 clauses, against 4 of 4 with the recorded model.

We did not measure a manual baseline.

## Risks
- **Model dependence.** L3 quality depends on the model chosen (demo 2 above). Mitigation in place: L3 claims
  are kept only if their quote matches the served evidence, and a failed L3 attempt is graded as a failure
  rather than accepted.
- **No authentication.** Requester and reviewer are stated names, so the maker-checker separation is only as
  strong as those names. An identity provider is needed before real use.
- **Audit trail in memory.** It verifies and is signed, but a restart loses it. Persistent storage is needed.
- **Hand-set starting scores.** Seed scores are configured, not measured, so early selections reflect our
  assumptions until real outcomes update them.
- **Narrow scope.** One domain (vendor incidents), six synthetic vendors, a fixed capability catalogue. A
  question that needs a new capability is reported as a gap.
- **Report readability.** Findings are terse and use record IDs, which takes some learning for reviewers.

## Next steps
1. Add sign-in and roles, so reviewers and approvers are authenticated users.
2. Store the audit chain and its signed checkpoints in a database.
3. Measure starting scores by running each agent level on a qualification set.
4. Make findings easier to read: full names, units, and grouping by question.
5. Grow the marketplace: more capabilities (e.g. regulatory notification, today's gap) and more domains. A new
   agent needs a card, a seed score and an executor, with no change to the marketplace, gateway or
   orchestrator.
6. Pilot on a real vendor incident runbook with the third-party risk team, keeping all data synthetic or
   anonymised until approved.
