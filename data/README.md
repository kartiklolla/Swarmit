# Synthetic data — Harbor Bank vendor incident (owner: Part 4)

Fictional bank, vendors, people and addresses. No production or confidential data. Emails use
`example.com` / `harborbank.example`. Story and required elements: `docs/PLAN.md` §2.1.

```bash
python data/generate.py   # rebuild data/evidence/*.jsonl (deterministic, fixed seed)
python data/check.py      # schemas, foreign keys, every Challenge Overview element; exit 1 on failure
```

`code/test/gateway/test_data_check.py` runs the same checks under pytest.

## Assumptions

- "Today" for every scenario is **2026-02-12** (`scenarios.yaml: as_of`). Transfer history runs 2024-12-01 → 2026-02-11.
- One domain: `third_party_risk`. Agents outside it are ineligible.
- Swarm grants may include only `public` and `internal` data. `restricted-pii` needs a human-approved
  `request_access`; `restricted-privileged` is never grantable.
- Registry files are analytical inputs: they must not name scenario vendors or hint at outcomes
  (`check.py` enforces this, comments included). Answers live only in `eval/`.
- Simulated latency is deterministic (`tools.yaml`): one function, `swarm.gateway.tools.scan_ms`, used by both the gateway and `check.py`.
- Seed scores are placeholders until the qualification runner (P1) exists.

## Registry (`data/registry/`)

| File | Contents |
|---|---|
| `capabilities.yaml` | 11 capabilities: `id, description, consumes, produces` (= `contracts.Capability`) plus `ps_role` and `coverage` (how P1 computes C). Also `intake_types`, `builtin_types`, `domain` |
| `agents.yaml` | 15 agent cards (= `contracts.AgentCard`): capability mapping, I/O types, levels (cost, sla_ms, knobs), tools, permissions, data class, domains, health. 3 card-only decoys |
| `tools.yaml` | 13 tools: source file, data class, required permission, args, latency model (`base_ms`, `per_record_ms`, optional `index_on` + `indexed_per_record_ms`). `llm.base_ms`: simulated latency per LLM proxy call |
| `access.yaml` | data classes, what a swarm may be granted, escalation rules |
| `seed_scores.yaml` | starting competence R per agent and level |

Where each dataset from the Challenge Overview §4 prompt lives:

| Prompt dataset | Here |
|---|---|
| agents | `agents.yaml` |
| capabilities | `capabilities.yaml` |
| agent-capability mappings | `agents.yaml` → each card's `capabilities` (one source of truth, not copied into a separate file) |
| permissions | `access.yaml` (classes, grantable) + `tools.yaml` (`permission` per tool) + each card's `permissions` |
| tools and evidence sources | `tools.yaml` (tool → `source` file in `evidence/`) |
| agent availability / health | each card's `health` (initial value; live health is updated at runtime from timeouts and crashes, v1 R2) |
| cost and latency estimates | each card's `levels` (`cost`, `sla_ms`) + `tools.yaml` latency model |
| execution history (optional) | not provided; `seed_scores.yaml` stands in until the qualification runner exists |
| domain evidence | `evidence/*.jsonl` |
| investigation scenarios | `data/scenarios.yaml` |
| evaluation-only expected outcomes | `eval/expected_outcomes.yaml` |

## Evidence (`data/evidence/*.jsonl`)

Every row is a `contracts.EvidenceRecord`: `id, source, ts, entity_ids, text, classification, fields`.
Agents cite `text`; `fields` holds the structured values.

| Source (tool) | Rows | Class | Key `fields` |
|---|---|---|---|
| `entities` (`vendors.get`) | 32 | internal | `name, type, aliases`, vendor `tier, service` |
| `graph` (`graph.neighbors`) | 37 | internal | `src, relation, dst, status` |
| `contracts` (`contracts.get`) | 37 | internal | `contract_id`, `vendor_id` (the contracting party; one row per clause) |
| `transfers` (`transfers.search`) | 1730 | internal | `feed_id, vendor_id, fields, unencrypted_fields, record_count, protocol` |
| `assessments` (`assessments.get`) | 10 | internal | — |
| `notices` (`notices.search`) | 6 | public | — |
| `incidents` (`incidents.search`) | 6 | internal | — (two contain customer names: tokenizer input) |
| `changes` (`changes.search`) | 6 | internal | — |
| `policies` (`policies.get`) | 8 | internal | — |
| `taxonomy` (`taxonomy.get`) | 10 | internal | `parent` |
| `datashare` (`datashare.count`) | 12 | internal | `vendor_id, data_type, customers, feed_id` (aggregates only) |
| `customers` (`customers.lookup`) | 60 | **restricted-pii** | `name, dob, address, email, account_last4` |
| `legal_notes` (`legal.notes`) | 2 | **restricted-privileged** | — |

## Inputs and answers

- `data/scenarios.yaml`: the objectives typed in demos S1–S4 (plus S1B, the consistency rerun). Inputs only.
- `eval/expected_outcomes.yaml`: **evaluation only** — expected capabilities, gaps, hypotheses,
  contradictions, conflicts, policy findings and answers. Runtime code must never read it.
