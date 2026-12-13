"""Evidence-labelled MDR release and topic metadata."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

MONTH = r"January|February|March|April|May|June|July|August|September|October|November|December"
YEAR = r"(?:19|20)\d{2}"
CYCLE = re.compile(rf"(?<!\d)({YEAR})\s*[-_/–]\s*({YEAR})(?!\d)")
DATE = re.compile(rf"(?<!\d)({YEAR})[_-](0[1-9]|1[0-2])[_-]([0-3]\d)(?!\d)")
MONTH_YEAR = re.compile(rf"(?i)(?<![A-Za-z])({MONTH})\s*[-_ ]?\s*({YEAR})(?!\d)")
ISO_YEAR = re.compile(rf"(?<![A-Za-z0-9])({YEAR})(?!\d)")


def release_metadata(rel_path: str, text: str = "") -> dict:
    """Keep title/filename evidence separate from a confirmed maintenance cycle."""
    filename = PurePosixPath(rel_path).stem
    # ISO20022 is a fixed standard prefix, never a publication year.
    filename = re.sub(r"(?i)^ISO20022[_-]?", "", filename)
    header_lines = [line.strip("* ") for line in text.splitlines()[:20]
                    if not re.search(r"(?i)^\s*\**\s*approved\s+by\b", line)]
    explicit_header = "\n".join(line for line in header_lines
                                if re.search(r"(?i)\b(?:maintenance|edition|release)\b", line))
    cycle_header = "\n".join(header_lines)
    candidates: list[dict] = []
    for source, value in (("source_header", explicit_header), ("filename", filename)):
        match = CYCLE.search(value) or (CYCLE.search(cycle_header) if source == "source_header" else None)
        if match:
            candidates.append({"value": f"{match[1]}-{match[2]}", "kind": "MAINTENANCE_CYCLE",
                               "method": source, "cycle_start": match[1], "cycle_end": match[2]})
            continue
        match = DATE.search(value)
        if match:
            candidates.append({"value": f"{match[1]}-{match[2]}-{match[3]}", "kind": "DOCUMENT_DATE",
                               "method": source})
            continue
        match = MONTH_YEAR.search(value)
        if match:
            candidates.append({"value": f"{match[1].title()} {match[2]}", "kind": "DOCUMENT_DATE",
                               "method": source})
            continue
        match = ISO_YEAR.search(value)
        if match:
            candidates.append({"value": match[1], "kind": "YEAR_CANDIDATE", "method": source})
    cycles = {c["value"] for c in candidates if c["kind"] == "MAINTENANCE_CYCLE"}
    if len(cycles) > 1:
        status, value = "CONFLICTING", None
    elif cycles:
        value = next(iter(cycles))
        status = "SOURCE_DOCUMENTED" if any(c["value"] == value and c["method"] == "source_header" for c in candidates) else "CANDIDATE"
    elif candidates:
        value = candidates[0]["value"]
        status = "SOURCE_DOCUMENTED" if candidates[0]["method"] == "source_header" else "CANDIDATE"
    else:
        value, status = None, "UNKNOWN"
    title = next((line.strip("* ") for line in text.splitlines()[:12]
                  if line.strip() and "ISO 20022" not in line and "Message Definition Report" not in line
                  and not line.lower().startswith(("approved by", "edition "))), None)
    business_area = re.search(r"(?im)^\|\s*Business areas?\s*\|\s*([^|]+)\|", text)
    domain = business_area[1].split("(", 1)[0].strip(" .") if business_area else "UNKNOWN"
    return {"status": status, "value": value, "candidates": candidates,
            "message_set": title, "message_set_method": "source_header" if title else "UNKNOWN",
            "business_domain": domain,
            "domain_assignment_method": "business_areas_table" if business_area else "NOT_ASSESSED"}
