# Agent Swarm Marketplace: Domain Context & Synthetic Data Prompt

## 1. Essential Domain Context

- **AI Agent:** A software component that receives an objective, reasons about a bounded task, uses permitted tools or data, and returns a structured result (using an LLM, deterministic code, search, rules, a graph, or a combination).
- **Capability:** What an agent can do, independent of the agent's name (e.g., retrieve evidence, classify a problem, analyze application dependencies, interpret a policy, summarize a document, test a hypothesis, detect contradictions, assess confidence, validate citations).
- **Agent Registry / Marketplace:** A searchable catalogue of agents and their contracts (identity/version, capabilities, accepted input types, output schema, supported domains, required permissions, cost/latency estimates, availability/health, limitations, and quality/reliability info).
- **Swarm:** A temporary group of agents assembled to achieve an objective, which may adapt while work is in progress.
- **Delegation:** Assigning a bounded task to another agent, including task objective, relevant context, permitted tools/evidence, expected output format, deadline/step/cost limits, and completion/failure states.
- **Human Oversight:** A human reviewer retains authority over consequential conclusions or actions.
- **Auditability:** A reconstructable record of which agents were considered, selected/rejected, tasks delegated, data/tools used, results returned, disagreements, final assembly, reviewer decision, and swarm dissolution.

---

## 2. Demonstration Domain Guidelines

Choose a domain where a complex objective reasonably requires multiple kinds of expertise, such as:

- technology incident investigation;
- customer issue resolution;
- payment exception investigation;
- security alert triage;
- policy or compliance assessment;
- software modernization planning;
- enterprise knowledge discovery;
- operational optimization.

The domain should be understandable from the synthetic materials created, contain sufficient ambiguity to require collaboration, and avoid depending on confidential organizational knowledge.

---

## 3. Synthetic Data Expectations

Generate synthetic data for both the **agent ecosystem** and the **chosen investigation domain** (no production or confidential data).

### Agent-Ecosystem Data

- Agent registry and capability catalogue (with enough overlap and variation to make selection meaningful);
- Agent-to-capability mappings;
- Input and output schemas;
- Permissions and resource policies;
- Tool catalogue;
- Availability and health status;
- Cost and latency estimates;
- Optional execution history or quality observations.

### Domain Data

Create domain-appropriate evidence (for example, an incident investigation might include application inventory, dependencies, telemetry, alerts, changes, incidents, runbooks, and policy constraints) that includes:

- evidence supporting more than one hypothesis;
- records relevant to different capabilities;
- unrelated noise;
- missing or incomplete evidence;
- at least one contradiction;
- at least one authorization-restricted resource;
- at least one condition that appears only during execution.

### Scenario Data

Prepare at least three scenarios testing different marketplace behaviors:

1. **Different expertise:** objectives requiring different combinations of capabilities.
2. **Changing need:** execution reveals the need to recruit, replace, or release an agent.
3. **Exception or boundary:** missing capability, agent failure, conflicting result, or unauthorized request requires adaptation or escalation.

Keep expected scenario outcomes in a separate evaluation-only file isolated from the selection or reasoning components.

---

## 4. Synthetic Data Generation Prompt

Adapt the following prompt to your chosen demonstration domain and architecture:

```text
Act as a synthetic scenario designer for an Agent Swarm Marketplace hackathon.

Create a fictional domain in which complex objectives require several specialized agents. Suitable domains include technology incidents, payment exceptions, security investigations, policy assessments, customer issue resolution, software modernization, or enterprise knowledge discovery.

First propose:
1. the domain and the types of objectives users will submit;
2. the specialized capabilities that may be needed;
3. alternative agents with overlapping or partially matching capabilities;
4. the evidence sources and tools available;
5. realistic authorization and availability constraints;
6. three scenarios that require different swarm compositions;
7. conditions that force the swarm to adapt during execution.

Then propose machine-readable datasets for:
- agents;
- capabilities;
- agent-capability mappings;
- permissions;
- tools and evidence sources;
- agent availability or health;
- domain evidence;
- investigation scenarios;
- evaluation-only expected outcomes.

DESIGN REQUIREMENTS
- Do not hardcode an agent list into each scenario.
- Provide structured capability descriptions suitable for semantic or rule-based matching.
- Include overlapping agents so selection requires trade-offs.
- Include at least one agent that appears relevant but is ineligible because of input, permission, domain, availability, or output constraints.
- Include at least one capability gap.
- Include at least one temporary agent failure or timeout.
- Include at least one conflicting pair of agent outputs.
- Include at least one restricted evidence source.
- Include irrelevant evidence and plausible false leads.
- Make one scenario reveal a new required capability only after initial evidence is examined.
- Keep consequential conclusions subject to human review.
- Use stable fictional identifiers and no personal, production, or confidential data.

Do not reveal the correct swarm in the analytical input files. Store expected capabilities, acceptable swarm variations, expected exceptions, and expected final outcome in a separate evaluation-only file.

Before generating data, explain the assumptions and validate that foreign keys, permissions, scenario conditions, and expected outcomes are internally consistent. Produce each dataset separately with a concise data dictionary.
```
