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
