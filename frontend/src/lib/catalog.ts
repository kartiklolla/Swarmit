import {
  ActivityIcon, ArrowLeftRightIcon, Building2Icon, CalculatorIcon, ClipboardCheckIcon,
  FileTextIcon, LandmarkIcon, ScaleIcon, Share2Icon, SwordsIcon, TagsIcon,
  type LucideIcon,
} from "lucide-react"

export const AGENT_NAMES: Record<string, string> = {
  "taxonomy": "Taxonomy",
  "kg": "Knowledge Graph",
  "contract-reader": "ContractReader",
  "transferlog-k": "TransferLog-K",
  "transferlog-o": "TransferLog-O",
  "assessment-reader": "AssessmentReader",
  "fourth-party": "FourthParty",
  "policy": "Policy",
  "risk-analysis": "RiskAnalysis",
  "challenge": "Challenge",
  "quickcount": "QuickCount",
  "exposure-calc": "ExposureCalc",
  "legal-counsel": "LegalCounsel",
  "cardvendor-analyst": "CardVendor Analyst",
  "policywatch": "PolicyWatch",
}

export const AGENT_VENDORS: Record<string, string> = {
  "taxonomy": "Harbor in-house",
  "kg": "Harbor in-house",
  "contract-reader": "Harbor in-house",
  "transferlog-k": "Kestrel Data Tools",
  "transferlog-o": "Orbis Analytics",
  "assessment-reader": "Harbor in-house",
  "fourth-party": "Harbor in-house",
  "policy": "Harbor in-house",
  "risk-analysis": "Harbor in-house",
  "challenge": "Harbor in-house",
  "quickcount": "Fastlane Analytics",
  "exposure-calc": "Harbor in-house",
  "legal-counsel": "Lexbridge Advisory",
  "cardvendor-analyst": "CardSure",
  "policywatch": "Compliance Hub",
}

export const CAPABILITY_TYPES: Record<string, { label: string; icon: LucideIcon }> = {
  "risk.taxonomy.classify": { label: "Taxonomy", icon: TagsIcon },
  "kg.dependencies": { label: "Knowledge graph", icon: Share2Icon },
  "evidence.contract.review": { label: "Evidence · contracts", icon: FileTextIcon },
  "evidence.transfers.scan": { label: "Evidence · transfer logs", icon: ArrowLeftRightIcon },
  "evidence.assessment.read": { label: "Evidence · assessments", icon: ClipboardCheckIcon },
  "third_party.fourth_party.assess": { label: "Fourth-party risk", icon: Building2Icon },
  "exposure.count": { label: "Exposure", icon: CalculatorIcon },
  "policy.check": { label: "Policy", icon: ScaleIcon },
  "risk.analyze": { label: "Risk analysis", icon: ActivityIcon },
  "regulatory.notification.assess": { label: "Regulatory", icon: LandmarkIcon },
  "evidence.challenge": { label: "Challenger", icon: SwordsIcon },
}

export const agentName = (id: string) => AGENT_NAMES[id] ?? id
export const agentVendor = (id: string) => AGENT_VENDORS[id] ?? id
export const capabilityType = (capability: string) =>
  CAPABILITY_TYPES[capability] ?? { label: capability, icon: TagsIcon }

export const capabilityLabel = (capability: string) => capabilityType(capability).label

export const shortHash = (hash: string | null | undefined, n = 8) =>
  hash ? hash.slice(0, n) : "—"

export const CAPABILITY_PURPOSE: Record<string, string> = {
  "risk.taxonomy.classify":
    "Classify a third-party event into the bank's risk taxonomy (L1/L2/L3 path) and name the risk categories it touches.",
  "kg.dependencies":
    "Map a vendor's dependencies — services, business processes, applications, data feeds, data types and covering controls.",
  "evidence.contract.review":
    "Read vendor contracts and extract the security-relevant clauses; report named subcontractors as vendor references.",
  "evidence.transfers.scan":
    "Scan outbound data-transfer logs for a vendor or data type over a time window; report fields sent and whether they were encrypted.",
  "evidence.assessment.read":
    "Read vendor assurance material — questionnaires, SOC 2 reports, attestations — and report what the vendor claims.",
  "third_party.fourth_party.assess":
    "Assess a fourth party (a vendor's subcontractor) from contracts, public notices and any assurance supplied.",
  "exposure.count":
    "Count how many customers' records a vendor holds, by data type, from data-sharing aggregates.",
  "policy.check":
    "Check facts about a vendor against third-party risk and security policies; report each clause as met or breached.",
  "risk.analyze":
    "Build competing exposure hypotheses from dependencies and findings, rank them by evidence, and rate severity.",
  "regulatory.notification.assess":
    "Advise whether the incident must be notified to regulators, using privileged legal analysis.",
  "evidence.challenge":
    "Re-check every claim's citations, look for counter-evidence and contradictions, and give each claim a verdict.",
}

export const AGENT_STRENGTH: Record<string, string> = {
  "taxonomy": "classify a vendor data breach into the risk taxonomy",
  "kg": "find which processes, feeds and controls depend on a given vendor",
  "contract-reader": "find the breach-notification and subcontracting clauses in a vendor contract",
  "transferlog-k": "list every file sent to a vendor in the last 90 days",
  "transferlog-o": "find which vendors received a given data field this year",
  "assessment-reader": "summarise what a vendor attests about encryption and incident notice",
  "fourth-party": "assess a subcontractor named in a vendor contract",
  "policy": "decide whether a vendor met the incident-notice rules",
  "risk-analysis": "work out which data path explains the exposure, and how severe it is",
  "challenge": "check each claim's citations and look for counter-evidence",
  "quickcount": "count customers whose data a vendor holds, by data type",
  "exposure-calc": "count customers whose data a vendor holds, by data type",
  "legal-counsel": "decide whether an incident must be reported to the regulator",
  "cardvendor-analyst": "review a card processor's PCI attestation",
  "policywatch": "check vendor facts against policy",
}

export const AGENT_LIMIT: Record<string, string> = {
  "taxonomy": "does not assess severity",
  "kg": "sees only relationships recorded in the dependency graph",
  "contract-reader": "L1 matches standard clause headings only",
  "transferlog-k": "pulls the whole window, then filters",
  "transferlog-o": "queries by data field first; needs a field or vendor to filter on",
  "assessment-reader": "reports vendor claims; does not verify them",
  "fourth-party": "only what the vendor supplied plus public notices",
  "policy": "rules only for third-party and security policies",
  "risk-analysis": "ranks only hypotheses supported by findings it receives",
  "challenge": "never checks claims it produced",
  "exposure-calc": "aggregates only, never individual customers",
  "legal-counsel": "needs privileged legal material",
  "cardvendor-analyst": "card-processing vendors only",
}

export const LEVEL_COST: Record<string, number> = { L1: 1, L2: 2, L3: 5 }

export const capabilityPurpose = (capability: string) => CAPABILITY_PURPOSE[capability] ?? ""
export const agentStrength = (id: string) => AGENT_STRENGTH[id] ?? ""
export const agentLimit = (id: string) => AGENT_LIMIT[id] ?? ""

/** consumes/produces from data/registry/capabilities.yaml; fallback for runtime nodes missing from plan.nodes. */
export const CAPABILITY_IO: Record<string, { consumes: string[]; produces: string[] }> = {
  "risk.taxonomy.classify": {
    consumes: ["entity_set", "objective_spec"], produces: ["taxonomy_class"],
  },
  "kg.dependencies": { consumes: ["entity_set"], produces: ["dependency_graph"] },
  "evidence.contract.review": {
    consumes: ["entity_set"], produces: ["contract_findings", "vendor_ref"],
  },
  "evidence.transfers.scan": {
    consumes: ["entity_set", "time_window"], produces: ["transfer_findings"],
  },
  "evidence.assessment.read": { consumes: ["entity_set"], produces: ["assessment_findings"] },
  "third_party.fourth_party.assess": { consumes: ["vendor_ref"], produces: ["assessment_findings"] },
  "exposure.count": {
    consumes: ["entity_set", "dependency_graph"], produces: ["exposure_count"],
  },
  "policy.check": {
    consumes: ["contract_findings", "assessment_findings", "transfer_findings", "taxonomy_class"],
    produces: ["policy_findings"],
  },
  "risk.analyze": {
    consumes: ["dependency_graph", "contract_findings", "transfer_findings", "assessment_findings"],
    produces: ["hypotheses"],
  },
  "regulatory.notification.assess": { consumes: ["hypotheses"], produces: ["notification_view"] },
  "evidence.challenge": { consumes: ["claims"], produces: ["verdicts"] },
}

export const capabilityIO = (capability: string) =>
  CAPABILITY_IO[capability] ?? { consumes: [], produces: [] }
