"""PII tokens and vault (docs/PLAN.md §8, v1 D4).

Token = <TYPE_ + HMAC(root_salt, value)[:8] + >, stable within one root investigation.
Tokenized: values of the bank's customer person fields (any case), plus any email address not on the
bank's own domain (role mailboxes like vendor-mgmt@harborbank.example are evidence, not PII).
"""
import hashlib
import hmac
import re
import secrets

PERSON_FIELDS = {"name": "NAME", "dob": "DOB", "address": "ADDR", "email": "EMAIL", "account_last4": "ACCT"}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
TOKEN = re.compile(r"<([A-Z]+)_[0-9a-f]{8}>")
BANK_DOMAIN = "harborbank.example"


class Sealed(Exception):
    """Reveal after the vault was sealed at dissolution."""


class Vault:
    def __init__(self, customers: list[dict]):
        self._known = {}  # lowercased value -> (type, stored value); free-text matching ignores case
        for c in customers:
            for f, t in PERSON_FIELDS.items():
                if f != "account_last4" and c["fields"].get(f):  # 4 digits: too common to match in free text
                    self._known[c["fields"][f].lower()] = (t, c["fields"][f])
        # longest first so "24 Mill Lane, Saltford" wins over any shorter overlap
        self._pattern = re.compile(r"\b(?:" + "|".join(re.escape(v) for v in sorted(self._known, key=len, reverse=True))
                                   + r")\b", re.IGNORECASE)
        self._salts: dict[str, bytes] = {}
        self._tokens: dict[str, dict[str, str]] = {}  # investigation -> token -> value
        self._sealed: set[str] = set()

    def _token(self, inv: str, kind: str, value: str) -> str:
        salt = self._salts.setdefault(inv, secrets.token_bytes(32))
        tok = f"<{kind}_{hmac.new(salt, value.encode(), hashlib.sha256).hexdigest()[:8]}>"
        self._tokens.setdefault(inv, {})[tok] = value
        return tok

    def tokenize(self, inv: str, text: str) -> str:
        text = self._pattern.sub(lambda m: self._token(inv, *self._known[m.group().lower()]), text)
        return EMAIL.sub(lambda m: m.group() if m.group().lower().endswith("@" + BANK_DOMAIN)
                         else self._token(inv, "EMAIL", m.group()), text)

    def tokenize_record(self, inv: str, rec: dict) -> dict:
        """Text and string fields. A customer record's own person fields are tokenized whole, and
        their values (account_last4 included) are replaced in that record's text too."""
        own = {k: v for k, v in rec["fields"].items() if k in PERSON_FIELDS and isinstance(v, str)
               and (k == "account_last4" or v.lower() in self._known)}
        text = self.tokenize(inv, rec["text"])
        for k, v in own.items():
            text = re.sub(rf"\b{re.escape(v)}\b", self._token(inv, PERSON_FIELDS[k], v), text)

        def field(k, v):
            if k in own:
                return self._token(inv, PERSON_FIELDS[k], v)
            if isinstance(v, str):
                return self.tokenize(inv, v)
            if isinstance(v, list):
                return [field(None, x) for x in v]
            return v
        return rec | {"text": text, "fields": {k: field(k, v) for k, v in rec["fields"].items()}}

    def reveal(self, inv: str, token: str) -> str:
        if inv in self._sealed:
            raise Sealed(inv)
        if token not in self._tokens.get(inv, {}):
            raise ValueError(f"unknown token {token} in {inv}")
        return self._tokens[inv][token]

    def seal(self, inv: str) -> None:
        self._sealed.add(inv)
        self._tokens.pop(inv, None)


def alias_tokens(texts: list[str]) -> dict[str, str]:
    """Token -> <TYPE_n> by order of first appearance. What leaves for the external LLM then no longer
    depends on the investigation's salt, so the same prompt hashes the same in every run (LLM cache)."""
    out, count = {}, {}
    for t in texts:
        for m in TOKEN.finditer(t):
            if m.group() not in out:
                count[m.group(1)] = count.get(m.group(1), 0) + 1
                out[m.group()] = f"<{m.group(1)}_{count[m.group(1)]}>"
    return out
