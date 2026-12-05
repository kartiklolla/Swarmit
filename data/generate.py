"""Builds data/evidence/*.jsonl for the Harbor Bank / Cobalt story (docs/PLAN.md §2.1).

Every row is a contracts.EvidenceRecord. Deterministic (fixed seed): edit, rerun, then run data/check.py.
    python data/generate.py
All names, companies and addresses are fictional; emails use the reserved example domains.
"""
import json
import random
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).parent / "evidence"
START, AS_OF = date(2024, 12, 1), date(2026, 2, 12)  # transfer history start; "today" for scenarios
rng = random.Random(2026)


def rec(id, source, text, entity_ids, ts=None, classification="internal", **fields):
    return {"id": id, "source": source, "ts": ts, "entity_ids": entity_ids, "text": text,
            "classification": classification, "fields": fields}


def days(a: date, b: date):
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


# ── Entities (graph nodes, intake lookup) ───────────────────────────────────

ENTITIES = [
    # id, name, type, aliases, extra
    ("V-03", "Atlas Payroll Services", "vendor", ["Atlas"], {"tier": 2, "service": "employee payroll processing"}),
    ("V-05", "Northwind Card Processing", "vendor", ["Northwind"], {"tier": 1, "service": "card transaction processing"}),
    ("V-07", "Cobalt Data Services", "vendor", ["Cobalt", "Cobalt Data"], {"tier": 1, "service": "customer statement printing and mailing"}),
    ("V-09", "Brightline Analytics", "vendor", ["Brightline"], {"tier": 3, "service": "marketing analytics"}),
    ("V-14", "Sterling Archive", "vendor", ["Sterling"], {"tier": 2, "service": "records archiving"}),
    ("V-15", "Meridian KYC", "vendor", ["Meridian"], {"tier": 1, "service": "customer identity verification"}),
    ("FP-01", "PrintNest Ltd", "fourth_party", ["PrintNest"], {"engaged_by": "V-07"}),
    ("APP-STMT", "Statement Engine", "application", [], {}),
    ("APP-SFTP", "Managed File Transfer", "application", ["SFTP"], {}),
    ("APP-API-2", "Legacy Vendor API Gateway", "application", ["legacy API"], {"status": "decommissioned", "decommissioned": "2025-10-15"}),
    ("APP-KYC", "Onboarding KYC Service", "application", [], {}),
    ("APP-CRM", "Customer CRM", "application", ["CRM"], {}),
    ("APP-CARD", "Card Platform", "application", [], {}),
    ("APP-PAY", "Payroll System", "application", [], {}),
    ("APP-ARCH", "Archive Service", "application", [], {}),
    ("PR-STMT", "Customer statement production", "process", ["statements"], {}),
    ("PR-ONB", "Customer onboarding (KYC)", "process", ["onboarding"], {}),
    ("PR-MKT", "Marketing analytics", "process", [], {}),
    ("PR-CARD", "Card processing", "process", [], {}),
    ("PR-PAY", "Employee payroll", "process", ["payroll"], {}),
    ("PR-ARCH", "Records archiving", "process", [], {}),
    ("FD-1", "Legacy API feed to Cobalt", "data_feed", [], {"fields": ["name", "account_last4"], "status": "decommissioned"}),
    ("FD-2", "Payroll feed to Atlas", "data_feed", [], {"fields": ["employee_name", "salary"]}),
    ("FD-3", "Statement print feed to Cobalt", "data_feed", [], {"fields": ["name", "address", "dob"]}),
    ("FD-5", "KYC verification feed to Meridian", "data_feed", [], {"fields": ["name", "dob", "id_number"]}),
    ("FD-6", "Card settlement feed to Northwind", "data_feed", [], {"fields": ["card_token", "amount"]}),
    ("FD-8", "Statement archive feed to Sterling", "data_feed", [], {"fields": ["name", "address", "statement_pdf"]}),
    ("FD-9", "Marketing segment feed to Brightline", "data_feed", [], {"fields": ["postcode", "segment"]}),
    ("CTL-ENC-01", "Outbound customer data encrypted end to end", "control", [], {"last_test": "2025-09-12", "result": "pass"}),
    ("CTL-TPA-02", "Annual independent assurance for tier-1 vendors", "control", [], {"last_check": "2025-06-30", "result": "pass"}),
    ("CTL-NTF-04", "Vendor incident notice monitoring", "control", [], {}),
    ("CTL-SUB-05", "Fourth-party assessment before use", "control", [], {}),
]


def entities():
    for id, name, typ, aliases, extra in ENTITIES:
        detail = ", ".join(f"{k} {v}" for k, v in extra.items() if not isinstance(v, list))
        yield rec(id, "entities", f"{id} {name} ({typ.replace('_', ' ')}){': ' + detail if detail else ''}.",
                  [id], name=name, type=typ, aliases=aliases, **extra)


# ── Dependency graph ────────────────────────────────────────────────────────

EDGES = [
    # from, relation, to, status, as_of
    ("V-07", "provides", "PR-STMT", "active", "2025-12-31"),
    ("PR-STMT", "uses", "APP-STMT", "active", "2025-12-31"),
    ("APP-STMT", "sends", "FD-3", "active", "2025-12-31"),
    ("FD-3", "via", "APP-SFTP", "active", "2025-12-31"),
    ("FD-3", "to", "V-07", "active", "2025-12-31"),
    ("APP-API-2", "sends", "FD-1", "decommissioned", "2025-12-31"),
    ("FD-1", "to", "V-07", "decommissioned", "2025-12-31"),
    ("APP-API-2", "integrates_with", "V-07", "active", "2025-09-01"),  # stale CMDB extract: false lead H2
    ("V-15", "provides", "PR-ONB", "active", "2025-12-31"),
    ("PR-ONB", "uses", "APP-KYC", "active", "2025-12-31"),
    ("APP-KYC", "sends", "FD-5", "active", "2025-12-31"),
    ("FD-5", "to", "V-15", "active", "2025-12-31"),
    ("V-09", "provides", "PR-MKT", "active", "2025-12-31"),
    ("PR-MKT", "uses", "APP-CRM", "active", "2025-12-31"),
    ("APP-CRM", "sends", "FD-9", "active", "2025-12-31"),
    ("FD-9", "to", "V-09", "active", "2025-12-31"),
    ("V-05", "provides", "PR-CARD", "active", "2025-12-31"),
    ("PR-CARD", "uses", "APP-CARD", "active", "2025-12-31"),
    ("APP-CARD", "sends", "FD-6", "active", "2025-12-31"),
    ("FD-6", "to", "V-05", "active", "2025-12-31"),
    ("V-03", "provides", "PR-PAY", "active", "2025-12-31"),
    ("PR-PAY", "uses", "APP-PAY", "active", "2025-12-31"),
    ("APP-PAY", "sends", "FD-2", "active", "2025-12-31"),
    ("FD-2", "to", "V-03", "active", "2025-12-31"),
    ("V-14", "provides", "PR-ARCH", "active", "2025-12-31"),
    ("PR-ARCH", "uses", "APP-ARCH", "active", "2025-12-31"),
    ("APP-ARCH", "sends", "FD-8", "active", "2025-12-31"),
    ("FD-8", "to", "V-14", "active", "2025-12-31"),
    ("CTL-ENC-01", "covers", "FD-3", "active", "2025-12-31"),
    ("CTL-ENC-01", "covers", "FD-5", "active", "2025-12-31"),
    ("CTL-ENC-01", "covers", "FD-8", "active", "2025-12-31"),
    ("CTL-ENC-01", "covers", "FD-9", "active", "2025-12-31"),
    ("CTL-TPA-02", "covers", "V-07", "active", "2025-12-31"),
    ("CTL-TPA-02", "covers", "V-05", "active", "2025-12-31"),
    ("CTL-TPA-02", "covers", "V-15", "active", "2025-12-31"),
    ("CTL-NTF-04", "covers", "V-07", "active", "2025-12-31"),
    ("CTL-SUB-05", "covers", "V-07", "active", "2025-12-31"),
]


def graph():
    for i, (a, rel, b, status, as_of) in enumerate(EDGES, 1):
        yield rec(f"E-{i:03}", "graph", f"{a} {rel} {b} (status {status}, as of {as_of}).", [a, b],
                  ts=as_of, src=a, relation=rel, dst=b, status=status)


# ── Contracts (one record per clause) ───────────────────────────────────────

CONTRACTS = [
    # Harbor Bank - Cobalt MSA: standard headings (L1 finds all four clause types)
    ("CT-07-S1", ["V-07"], "2023-04-01", "1. Definitions. 'Security Incident' means any unauthorised access to or disclosure of Harbor Bank Data held by Supplier."),
    ("CT-07-S5", ["V-07"], "2023-04-01", "5. Data Protection and Encryption. Supplier shall encrypt all Harbor Bank Data in transit and at rest using industry-standard encryption."),
    ("CT-07-S9", ["V-07"], "2023-04-01", "9. Security Incident Notification. Supplier shall notify Harbor Bank of any Security Incident without undue delay and in any event within 72 hours of discovery, by written notice to the Third-Party Risk Office at the address in Schedule 1."),
    ("CT-07-S12", ["V-07"], "2023-04-01", "12. Audit Rights. Harbor Bank may audit Supplier's controls on 30 days' notice. Supplier shall provide a current SOC 2 Type II report every year."),
    ("CT-07-S14", ["V-07"], "2023-04-01", "14. Subcontracting. Supplier shall not subcontract any Services without Harbor Bank's prior written consent, except to the subcontractors listed in Schedule 3."),
    ("CT-07-S18", ["V-07"], "2023-04-01", "18. Fees. Fees are invoiced monthly in arrears per mailed statement."),
    ("CT-07-S20", ["V-07"], "2023-04-01", "20. Term and Termination. This Agreement runs for five years and renews annually unless terminated on 180 days' notice."),
    ("CT-07-SCH1", ["V-07"], "2025-06-01", "Schedule 1. Notices. Third-Party Risk Office, tprm-notices@harborbank.example. Updated 1 June 2025; the previous address vendor-mgmt@harborbank.example is retired."),
    ("CT-07-SCH3", ["V-07", "FP-01"], "2023-04-01", "Schedule 3. Listed Subcontractors. PrintNest Ltd - print production and enclosing of statement mailings."),
    # Cobalt - PrintNest subcontract, supplied by Cobalt: non-standard wording (defeats L1 headings)
    ("CT-PN-A2", ["FP-01", "V-07"], "2024-02-12", "Article 2 - Purpose. PrintNest produces and encloses printed matter from files entrusted by Cobalt."),
    ("CT-PN-A4", ["FP-01", "V-07"], "2024-02-12", "Article 4 - Further Parties. PrintNest may bring in onward providers for any part of the work, provided Cobalt is told in writing beforehand."),
    ("CT-PN-A7", ["FP-01", "V-07"], "2024-02-12", "Article 7 - Occurrences. Should any entrusted file be reached by persons without authority, PrintNest will advise Cobalt within five (5) business days of becoming aware."),
    ("CT-PN-A9", ["FP-01", "V-07"], "2024-02-12", "Article 9 - Safeguards. Files at rest are held on encrypted volumes; files in motion travel over secured channels."),
    ("CT-PN-A11", ["FP-01", "V-07"], "2024-02-12", "Article 11 - Inspection. Cobalt, and any client of Cobalt, may examine PrintNest's premises and records once a year."),
    ("CT-PN-A14", ["FP-01", "V-07"], "2024-02-12", "Article 14 - Remuneration. Cobalt pays PrintNest per thousand items enclosed."),
    # Other vendors: standard headings, so questions beyond the demos get full answers (not in the demo story)
    ("CT-03-S5", ["V-03"], "2022-07-01", "5. Data Protection and Encryption. Supplier shall encrypt all payroll files in transit over SFTP and at rest."),
    ("CT-03-S9", ["V-03"], "2022-07-01", "9. Security Incident Notification. Supplier shall notify Harbor Bank of any Security Incident within 72 hours of discovery."),
    ("CT-03-S12", ["V-03"], "2022-07-01", "12. Audit Rights. Harbor Bank may audit Supplier once a year on 30 days' notice. Supplier shall provide a current SOC 2 Type II report every year."),
    ("CT-03-S14", ["V-03"], "2022-07-01", "14. Subcontracting. Supplier shall not subcontract any Services without Harbor Bank's prior written consent."),
    ("CT-05-S5", ["V-05"], "2021-05-01", "5. Data Protection and Encryption. Supplier shall encrypt card data in transit and at rest as required by PCI DSS."),
    ("CT-05-S8", ["V-05"], "2021-05-01", "8. Card Data. Supplier shall comply with PCI DSS and process only tokenised card numbers."),
    ("CT-05-S9", ["V-05"], "2021-05-01", "9. Security Incident Notification. Supplier shall notify Harbor Bank of any Security Incident within 24 hours of discovery."),
    ("CT-05-S12", ["V-05"], "2021-05-01", "12. Audit Rights. Harbor Bank may audit Supplier on 15 days' notice. Supplier shall provide its PCI DSS attestation of compliance every year."),
    ("CT-05-S14", ["V-05"], "2021-05-01", "14. Subcontracting. Supplier may subcontract card processing only to PCI DSS compliant processors, with Harbor Bank's prior written consent."),
    ("CT-09-S5", ["V-09"], "2024-01-15", "5. Data Protection and Encryption. Supplier shall encrypt all Harbor Bank Data in transit and at rest."),
    ("CT-09-S6", ["V-09"], "2024-01-15", "6. Data Scope. Supplier receives only aggregated postcode and customer segment data. No direct identifiers are provided."),
    ("CT-09-S9", ["V-09"], "2024-01-15", "9. Security Incident Notification. Supplier shall notify Harbor Bank of any Security Incident within 96 hours of discovery."),
    ("CT-09-S12", ["V-09"], "2024-01-15", "12. Audit Rights. Harbor Bank may audit Supplier once every two years on 30 days' notice."),
    ("CT-09-S14", ["V-09"], "2024-01-15", "14. Subcontracting. Supplier may subcontract analytics hosting after giving Harbor Bank 30 days' written notice."),
    ("CT-14-S5", ["V-14"], "2023-09-01", "5. Data Protection and Encryption. Supplier shall encrypt archived records at rest and in transit."),
    ("CT-14-S9", ["V-14"], "2023-09-01", "9. Security Incident Notification. Supplier shall notify Harbor Bank of any Security Incident within 72 hours of discovery."),
    ("CT-14-S12", ["V-14"], "2023-09-01", "12. Audit Rights. Harbor Bank may audit Supplier once a year on 30 days' notice. Supplier shall provide a current SOC 2 Type II report every year."),
    ("CT-14-S14", ["V-14"], "2023-09-01", "14. Subcontracting. Supplier shall not subcontract any Services without Harbor Bank's prior written consent."),
    ("CT-15-S5", ["V-15"], "2022-09-01", "5. Data Protection and Encryption. Supplier shall encrypt all identity documents and Harbor Bank Data in transit and at rest."),
    ("CT-15-S9", ["V-15"], "2022-09-01", "9. Security Incident Notification. Supplier shall notify Harbor Bank of any Security Incident within 48 hours of discovery."),
    ("CT-15-S12", ["V-15"], "2022-09-01", "12. Audit Rights. Harbor Bank may audit Supplier once a year on 30 days' notice. Supplier shall provide a current SOC 2 Type II report every year."),
    ("CT-15-S14", ["V-15"], "2022-09-01", "14. Subcontracting. Supplier shall not subcontract any Services without Harbor Bank's prior written consent."),
]


def contracts():
    for id, ents, ts, text in CONTRACTS:
        # vendor_id = the contracting party (first entity); contracts.get filters on it
        yield rec(id, "contracts", text, ents, ts=ts, contract_id=id.rsplit("-", 1)[0], vendor_id=ents[0])


# ── Data transfers (bulk, daily batches) ────────────────────────────────────

FEEDS = {
    # feed: (vendor, fields, protocol, schedule)
    "FD-1": ("V-07", ["name", "account_last4"], "API", "daily"),
    "FD-2": ("V-03", ["employee_name", "salary"], "SFTP", "biweekly"),
    "FD-3": ("V-07", ["name", "address", "dob"], "SFTP", "daily"),
    "FD-5": ("V-15", ["name", "dob", "id_number"], "API", "daily"),
    "FD-6": ("V-05", ["card_token", "amount"], "SFTP", "daily"),
    "FD-8": ("V-14", ["name", "address", "statement_pdf"], "SFTP", "monthly"),
    "FD-9": ("V-09", ["postcode", "segment"], "SFTP", "weekly"),
}
VENDOR_NAME = {id: name for id, name, *_ in ENTITIES}
FD1_END = date(2025, 10, 15)                          # CHG-2210 decommission
FD3_PLAIN_FROM = date(2025, 11, 4)                    # CHG-2188: address block outside PGP
FD3_GAP = (date(2026, 1, 5), date(2026, 1, 18))       # log shipper outage: missing evidence
FD9_ONE_OFF = date(2025, 8, 14)                       # Brightline batch that wrongly included dob


def scheduled(feed: str, d: date) -> bool:
    sched = FEEDS[feed][3]
    if feed == "FD-1" and d > FD1_END:
        return False
    if feed == "FD-3" and FD3_GAP[0] <= d <= FD3_GAP[1]:
        return False
    return {"daily": True, "biweekly": (d - START).days % 14 == 0,
            "weekly": d.weekday() == 0, "monthly": d.day == 1}[sched]


def transfers():
    for d in days(START, AS_OF - timedelta(days=1)):
        for feed, (vendor, fields, proto, _) in FEEDS.items():
            if not scheduled(feed, d) and not (feed == "FD-9" and d == FD9_ONE_OFF):
                continue
            fields = list(fields)
            plain: list[str] = []
            if feed == "FD-3" and d >= FD3_PLAIN_FROM:
                plain = ["address", "dob"]
            count = rng.randint(1400, 1800)
            if feed == "FD-9" and d == FD9_ONE_OFF:
                fields, plain, count = fields + ["dob"], ["dob"], 1612  # matches DATASHARE V-09 dob
            yield rec(
                f"TR-{feed}-{d:%Y%m%d}", "transfers",
                f"{feed} batch {d} to {vendor} ({VENDOR_NAME[vendor]}) via {proto}: {count:,} records; "
                f"fields {', '.join(fields)}; unencrypted fields: {', '.join(plain) or 'none'}.",
                [feed, vendor], ts=d.isoformat(), feed_id=feed, vendor_id=vendor, fields=fields,
                unencrypted_fields=plain, record_count=count, protocol=proto)


# ── Vendor assurance ────────────────────────────────────────────────────────

ASSESSMENTS = [
    ("AS-07-Q25", ["V-07"], "2025-03-10", "Cobalt security questionnaire 2025, Q14: Is all client data encrypted in transit and at rest? Answer: Yes, all Harbor Bank data is encrypted in transit and at rest."),
    ("AS-07-Q25B", ["V-07"], "2025-03-10", "Cobalt security questionnaire 2025, Q22: Do you use subcontractors for client data? Answer: Yes, as listed in our contract schedules."),
    ("AS-07-SOC2", ["V-07"], "2024-11-15", "SOC 2 Type II report for Cobalt Data Services, period 2023-10-01 to 2024-09-30, issued 2024-11-15, valid for 12 months from issue. No bridge letter has been received."),
    ("AS-07-ATT", ["V-07"], "2026-02-04", "Cobalt client attestation: Cobalt notified all affected clients of the security incident on 4 February 2026, within 24 hours of discovery."),
    ("AS-15-SOC2", ["V-15"], "2025-09-20", "SOC 2 Type II report for Meridian KYC, period 2024-08-01 to 2025-07-31, issued 2025-09-20, no exceptions."),
    ("AS-05-PCI", ["V-05"], "2025-07-01", "PCI DSS attestation of compliance for Northwind Card Processing, valid to 2026-06-30."),
    ("AS-09-Q25", ["V-09"], "2025-05-02", "Brightline questionnaire 2025: We receive only aggregated postcode and segment data from Harbor Bank and hold no dates of birth."),
    ("AS-03-Q25", ["V-03"], "2025-04-18", "Atlas Payroll questionnaire 2025: employee data encrypted in transit and at rest; no subcontractors."),
    ("AS-03-SOC2", ["V-03"], "2025-06-30", "SOC 2 Type II report for Atlas Payroll Services, period 2024-04-01 to 2025-03-31, issued 2025-06-30, no exceptions."),
    ("AS-14-SOC2", ["V-14"], "2025-03-01", "SOC 2 Type II report for Sterling Archive, period 2023-12-01 to 2024-11-30, issued 2025-03-01, one exception on access reviews."),
]

NOTICES = [
    ("NT-101", ["V-07"], "2026-02-03", "Cobalt Data Services statement: we detected unauthorised access to a print-file staging server between 28 January and 2 February 2026. Files on the server contained customer names, postal addresses and, for some clients, dates of birth."),
    ("NT-102", [], "2026-02-06", "Cobalt Logistics, a freight company based in Rotterdam, reports a ransomware attack on its warehouse management system."),
    ("NT-103", ["FP-01"], "2026-02-07", "PrintNest Ltd confirms that print files it received from a client affected by a recent security incident are being reviewed. No PrintNest systems were accessed."),
    ("NT-104", ["V-15"], "2025-11-20", "Meridian KYC releases version 4 of its identity verification API."),
    ("NT-105", ["V-05"], "2026-01-15", "Northwind Card Processing reports its settlement delay of 14 January is resolved."),
    ("NT-106", [], "2025-12-02", "Industry alert: phishing campaigns are targeting bank customers using personal details from third-party leaks."),
]

CHANGES = [
    ("CHG-2188", ["APP-STMT", "FD-3"], "2025-11-04", "Statement file format v4: date of birth added to the address block for age-verified mailings. The address block is sent outside the PGP-encrypted payload."),
    ("CHG-2210", ["APP-API-2", "FD-1", "V-07"], "2025-10-15", "Decommission legacy API integration with Cobalt Data Services. Cobalt confirmed deletion of all data received via FD-1; destruction certificate DC-0912 received 2025-10-20."),
    ("CHG-2150", ["APP-CARD"], "2025-09-10", "Card Platform security patch 7.2.1 applied."),
    ("CHG-2201", ["APP-CRM"], "2025-10-01", "Customer CRM upgraded to release 12."),
    ("CHG-2230", ["APP-PAY"], "2025-12-05", "Payroll tax tables updated for 2026."),
    ("CHG-2241", ["APP-SFTP"], "2026-01-20", "Managed File Transfer servers patched (operating system update)."),
]

POLICIES = [
    ("TPRM-01", "Vendors are tiered 1 to 3 by criticality. Tier 1 vendors handle customer personal data or support critical processes."),
    ("TPRM-02", "Tier 1 vendors must provide current independent assurance (SOC 2 Type II or equivalent) at all times. A lapse longer than 30 days must be escalated to the Third-Party Risk Office."),
    ("TPRM-04", "Vendors must notify the Third-Party Risk Office of any security incident affecting Harbor Bank data within 72 hours of discovery, at the notice address in their contract."),
    ("TPRM-05", "Fourth parties that handle Harbor Bank customer data must be assessed by the vendor, and the assessment provided to Harbor Bank, before use."),
    ("SEC-06", "Customer personal data must be encrypted end to end whenever it is sent to a third party."),
    ("REC-03", "Customer statements are retained for seven years."),
    ("PCI-01", "Card numbers may only leave Harbor Bank systems in tokenised form."),
    ("HR-02", "Employee payroll data may only be shared with the contracted payroll provider."),
]

TAXONOMY = [
    ("TX-OPS", None, "Operational risk: loss from failed processes, people, systems or external events."),
    ("TX-OPS-TPR", "TX-OPS", "Third-party risk: loss arising from vendors, suppliers and their subcontractors."),
    ("TX-OPS-TPR-BREACH", "TX-OPS-TPR", "Vendor data breach: unauthorised access to bank or customer data held by a vendor."),
    ("TX-OPS-TPR-FOURTH", "TX-OPS-TPR", "Fourth-party risk: exposure through a vendor's own subcontractors."),
    ("TX-OPS-TPR-CONC", "TX-OPS-TPR", "Vendor concentration: over-reliance on a single vendor."),
    ("TX-OPS-ISEC", "TX-OPS", "Information security risk: loss of confidentiality, integrity or availability."),
    ("TX-OPS-ISEC-TRANSIT", "TX-OPS-ISEC", "Data in transit exposure: personal data sent without adequate encryption."),
    ("TX-OPS-PROC", "TX-OPS", "Process execution risk: errors in transaction processing or delivery."),
    ("TX-COMP", None, "Compliance risk: breach of law, regulation or internal policy."),
    ("TX-COMP-PRIV", "TX-COMP", "Privacy breach: personal data used or disclosed unlawfully."),
]

# ── Restricted sources ──────────────────────────────────────────────────────

FIRST = ["Daniel", "Mei", "Priya", "Tomas", "Aisha", "Lucas", "Hana", "Omar", "Grace", "Ivan",
         "Sofia", "Kwame", "Elena", "Rahul", "Nora", "Felix", "Yuki", "Amara", "Leo", "Zara"]
LAST = ["Okafor", "Lin", "Raman", "Novak", "Haddad", "Silva", "Mori", "Farouk", "Byrne", "Petrov",
        "Costa", "Mensah", "Ionescu", "Iyer", "Lund", "Weber", "Sato", "Eze", "Moreau", "Khan"]
STREETS = ["Harbor Way", "Quay Street", "Lantern Row", "Mill Lane", "Ferry Road", "Beacon Close"]
TOWNS = ["Port Ellis", "Westmarch", "Dunmore Bay", "Saltford"]


def customers():
    names = rng.sample([f"{f} {l}" for f in FIRST for l in LAST], 60)
    for i, name in enumerate(names, 1):
        dob = date(1950, 1, 1) + timedelta(days=rng.randint(0, 19000))
        addr = f"{rng.randint(1, 140)} {rng.choice(STREETS)}, {rng.choice(TOWNS)}"
        email = f"{name.lower().replace(' ', '.')}@example.com"
        last4 = f"{rng.randint(0, 9999):04}"
        yield rec(f"CUST-{i:04}", "customers", f"{name}, born {dob}, {addr}, {email}, account ending {last4}.",
                  [f"CUST-{i:04}"], classification="restricted-pii",
                  name=name, dob=dob.isoformat(), address=addr, email=email, account_last4=last4)


def incidents(cust: list[dict]):
    c7, c23 = cust[6]["fields"]["name"], cust[22]["fields"]["name"]
    rows = [
        ("INC-4471", ["V-07"], "2026-02-09", "Vendor security incident: Cobalt Data Services. First notice received by the Third-Party Risk Office on 2026-02-09. Cobalt's original email of 2026-02-04 was sent to vendor-mgmt@harborbank.example, a mailbox retired on 2025-06-01."),
        ("INC-4475", ["V-07", "CUST-0007"], "2026-02-10", f"Customer complaint: {c7} reports a letter asking to verify the account that quoted the customer's date of birth and postal address."),
        ("INC-4480", ["V-07", "CUST-0023"], "2026-02-11", f"Customer complaint: {c23} received a phishing text message that referenced details from the latest statement."),
        ("INC-4310", ["V-05", "APP-CARD"], "2025-09-14", "Card terminal authorisations failed for 40 minutes after a network fault at Northwind."),
        ("INC-4388", ["V-03", "FD-2"], "2025-12-19", "Payroll file to Atlas Payroll arrived two hours late; salaries paid on time."),
        ("INC-4420", ["V-14", "APP-ARCH"], "2026-01-22", "Statement retrieval from Sterling Archive slow for one day."),
    ]
    for id, ents, ts, text in rows:
        yield rec(id, "incidents", text, ents, ts=ts)


LEGAL = [
    ("LN-01", ["V-07"], "2026-02-10", "Privileged and confidential. Counsel's preliminary view on whether the Cobalt incident must be reported to the banking regulator and to affected customers."),
    ("LN-02", ["V-07"], "2026-02-11", "Privileged and confidential. Notes from call with outside counsel on contractual remedies against Cobalt Data Services."),
]

DATASHARE = [
    # vendor, data_type, distinct customers, via
    ("V-07", "name", 48210, "FD-3"), ("V-07", "address", 48210, "FD-3"), ("V-07", "dob", 48210, "FD-3"),
    ("V-15", "name", 9850, "FD-5"), ("V-15", "dob", 9850, "FD-5"), ("V-15", "id_number", 9850, "FD-5"),
    ("V-09", "postcode", 120400, "FD-9"), ("V-09", "segment", 120400, "FD-9"), ("V-09", "dob", 1612, "FD-9"),
    ("V-14", "name", 61030, "FD-8"), ("V-14", "address", 61030, "FD-8"),
    ("V-05", "card_token", 88900, "FD-6"),
]


def simple(source, rows, **kw):
    for id, ents, ts, text in rows:
        yield rec(id, source, text, ents, ts=ts, **kw)


def build() -> dict[str, list[dict]]:
    cust = list(customers())
    return {
        "entities": list(entities()),
        "graph": list(graph()),
        "contracts": list(contracts()),
        "transfers": list(transfers()),
        "assessments": list(simple("assessments", ASSESSMENTS)),
        "notices": list(simple("notices", NOTICES, classification="public")),
        "incidents": list(incidents(cust)),
        "changes": list(simple("changes", CHANGES)),
        "policies": [rec(id, "policies", f"{id}. {text}", [], ts="2025-01-01") for id, text in POLICIES],
        "taxonomy": [rec(id, "taxonomy", text, [], parent=parent) for id, parent, text in TAXONOMY],
        "datashare": [rec(f"DS-{v}-{t}", "datashare", f"{v} ({VENDOR_NAME[v]}) holds {t} for {n:,} customers, via {via}.",
                          [v, via], ts=AS_OF.isoformat(), vendor_id=v, data_type=t, customers=n, feed_id=via)
                      for v, t, n, via in DATASHARE],
        "customers": cust,
        "legal_notes": list(simple("legal_notes", LEGAL, classification="restricted-privileged")),
    }


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for source, rows in build().items():
        with open(OUT / f"{source}.jsonl", "w") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"{source:12} {len(rows):5} records")
