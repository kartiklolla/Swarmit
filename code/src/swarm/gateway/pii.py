"""PII tokens and vault (docs/PLAN.md §8, v1 D4).

Token = <TYPE_ + HMAC(root_salt, value)[:8] + >, stable within one root investigation.
Tokenized: values of the bank's customer person fields, plus any email address not on the bank's
own domain (role mailboxes like vendor-mgmt@harborbank.example are evidence, not PII).
"""
import hashlib
import hmac
import re
import secrets

PERSON_FIELDS = {"name": "NAME", "dob": "DOB", "address": "ADDR", "email": "EMAIL"}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
BANK_DOMAIN = "harborbank.example"


class Sealed(Exception):
    """Reveal after the vault was sealed at dissolution."""


class Vault:
    def __init__(self, customers: list[dict]):
        known = {}  # value -> type
        for c in customers:
            known |= {c["fields"][f]: t for f, t in PERSON_FIELDS.items() if c["fields"].get(f)}
            known[c["fields"]["account_last4"]] = "ACCT"  # only inside customer records, see tokenize_record
        self._known = known
        # longest first so "24 Mill Lane, Saltford" wins over any shorter overlap
        self._pattern = re.compile("|".join(re.escape(v) for v in sorted(
            (v for v, t in known.items() if t != "ACCT"), key=len, reverse=True)))
        self._salts: dict[str, bytes] = {}
        self._tokens: dict[str, dict[str, str]] = {}  # investigation -> token -> value
        self._sealed: set[str] = set()

    def _token(self, inv: str, kind: str, value: str) -> str:
        salt = self._salts.setdefault(inv, secrets.token_bytes(32))
        tok = f"<{kind}_{hmac.new(salt, value.encode(), hashlib.sha256).hexdigest()[:8]}>"
        self._tokens.setdefault(inv, {})[tok] = value
        return tok

    def tokenize(self, inv: str, text: str) -> str:
        text = self._pattern.sub(lambda m: self._token(inv, self._known[m.group()], m.group()), text)
        return EMAIL.sub(lambda m: m.group() if m.group().lower().endswith("@" + BANK_DOMAIN)
                         else self._token(inv, "EMAIL", m.group()), text)

    def tokenize_record(self, inv: str, rec: dict) -> dict:
        """Text and string fields; a customer record's own fields are tokenized whole, by field."""
        def field(k, v):
            if isinstance(v, str):
                kind = "ACCT" if k == "account_last4" else PERSON_FIELDS.get(k)
                return self._token(inv, kind, v) if kind and v in self._known else self.tokenize(inv, v)
            if isinstance(v, list):
                return [field(k, x) for x in v]
            return v
        return rec | {"text": self.tokenize(inv, rec["text"]),
                      "fields": {k: field(k, v) for k, v in rec["fields"].items()}}

    def reveal(self, inv: str, token: str) -> str:
        if inv in self._sealed:
            raise Sealed(inv)
        return self._tokens[inv][token]

    def seal(self, inv: str) -> None:
        self._sealed.add(inv)
        self._tokens.pop(inv, None)
