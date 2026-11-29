import datetime
import re

from . import bank_statements as B

NUM = r"([\d,]+(?:\.\d+)?)"

IFRS_LABELS = {
    "eps": r"earnings per share|basic eps",
    "net_income": r"profit for the (?:period|year|year-to-date)|net (?:profit|income) after tax|profit after tax",
    "revenue": r"(?:total )?revenue(?:\s+and other income)?\b",
    "equity": r"total (?:shareholders'?|shareholders|holders'?|stockholders'?) (?:equity|funds)",
    "total_assets": r"total assets",
    "borrowings": r"(?:total )?(?:borrowings|interest[- ]bearing (?:borrowings|liabilities)|loans and borrowings)",
}


def parse_ifrs(pdf_path, overrides=None):
    labels = dict(IFRS_LABELS)
    if overrides:
        labels.update(overrides)
    reader = __import__("pypdf").PdfReader(pdf_path)
    found = {}
    for page in reader.pages:
        for line in (page.extract_text() or "").splitlines():
            for field, pattern in labels.items():
                if field in found:
                    continue
                nums = B._numbers_after(pattern, line)
                if nums:
                    found[field] = nums
    return found


def scale_factor(field_units_line=None):
    return 1e6
