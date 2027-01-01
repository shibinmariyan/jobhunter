"""Suggest job titles and skills from résumé text, locally and for the candidate to confirm."""
import re

from resume_sections import sections

SKILL_SECTION = re.compile(r"\b(?:skills|competenc(?:y|ies)|expertise)\b", re.I)
WORK_SECTION = re.compile(r"\b(?:experience|employment|work history|responsibilities)\b", re.I)
SOFT_SKILLS = re.compile(r"\b(?:soft|personal|interpersonal) skills\b", re.I)
TABLE_HEADING = re.compile(r"(?:skills? )?(?:categor(?:y|ies)|type|area|domain|group|field)(?: of \w+)?", re.I)
# First columns that name a group of skills: "Backend", "Programming Languages", "Tools".
GROUP = re.compile(r"(?:.*\b)?(?:languages?|databases?|tools?|frameworks?|librar(?:y|ies)|technolog(?:y|ies)|platforms?|"
                   r"methodolog(?:y|ies)|systems|concepts|skills|services|utilities|protocols|servers|environments?)|"
                   r"(?:front|back)[- ]?end(?: development)?|full[- ]?stack|cloud|dev ?ops|testing|web|mobile|data|design|security|"
                   r"infrastructure|architecture|analytics|monitoring|storage|caching|messaging|management|"
                   r"version control|ci/cd|others?|software|ides?|apis?|ai(?:/ml)?|machine learning", re.I)
LISTED = re.compile(r"[,;|•·]")
PARENTHESES = re.compile(r"\([^()]*\)")
MAX_ROLES, MAX_SKILLS, MAX_SKILL_WORDS = 8, 80, 3

# These say little alone, so a seniority word in front of them is kept.
GENERIC = {"engineer", "manager", "analyst", "consultant", "specialist", "officer", "director", "associate",
           "assistant", "executive", "coordinator", "representative", "technician", "supervisor", "lead",
           "administrator", "operator", "advisor", "planner", "editor", "writer", "trainer"}
OCCUPATIONS = GENERIC | {
    "developer", "programmer", "architect", "designer", "scientist", "tester", "accountant", "auditor",
    "bookkeeper", "buyer", "cashier", "chef", "clerk", "copywriter", "driver", "electrician", "instructor",
    "lawyer", "lecturer", "marketer", "mechanic", "nurse", "paralegal", "pharmacist", "photographer", "physician",
    "producer", "professor", "receptionist", "recruiter", "researcher", "secretary", "strategist", "teacher",
    "therapist", "translator", "tutor", "welder"}
# "Lead Generation Specialist" is a job in itself, not a senior one.
SENIORITY = re.compile(r"(?:senior|sr\.?|junior|jr\.?|principal|staff|trainee|entry[- ]level|mid[- ]level|"
                       r"lead(?!\s+generation))\s+", re.I)
TITLE_WORD = re.compile(r"(?:[A-Z][\w.+#/&'’-]*|of|and|&|for)")
TITLE_SEPARATOR = re.compile(r"\s*[|•·,;:\t]\s*|\s+[-–—@]\s+|\s{2,}|\s+at\s+")
LEVEL = re.compile(r"\s+(?:[IVX]+|\d+)$")
DATES = re.compile(r"\s+(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+)?(?:19|20)\d\d\b.*$", re.I)


def unique(values, limit):
    first = {}
    for value in values:
        first.setdefault(value.casefold(), value)
    return list(first.values())[:limit]


def job_title(text):
    """Return a searchable title when the whole text is a job title, else None."""
    text = LEVEL.sub("", DATES.sub("", text.strip(" .-–—")).strip())
    words = text.split()
    if not 1 <= len(words) <= 6 or words[-1].casefold() not in OCCUPATIONS:
        return None
    if not all(TITLE_WORD.fullmatch(word) for word in words):
        return None
    shorter = text
    while SENIORITY.match(shorter):
        shorter = SENIORITY.sub("", shorter, count=1)
    return text if shorter.casefold() in GENERIC else shorter


def titles(text):
    parts = TITLE_SEPARATOR.split(PARENTHESES.sub(" ", text))
    return [title for title in map(job_title, parts) if title]


def skills(text):
    text = PARENTHESES.sub(" ", text)
    label, colon, rest = text.partition(":")
    # "Languages: Python, Go" names a group before the skills in it.
    if colon and len(label.split()) <= 4:
        text = rest
    found = []
    for part in re.split(r"[,;|•·\t]|\s{2,}", text):
        skill = " ".join(part.split()).strip(" .-–—")
        # Longer phrases are descriptions, which no listing repeats word for word.
        if skill and len(skill.split()) <= MAX_SKILL_WORDS and not re.search(r"\b(?:and|or|with)\b", skill, re.I):
            found.append(skill)
    return found


def skill_labels(items):
    """Return each item's first column where it is a skill itself, or "" where it names a group of them."""
    rows = [item for item in items if item["type"] == "row"]

    def names_group(row):
        return bool(row["label"].endswith(":") or GROUP.fullmatch(row["label"]) or TABLE_HEADING.fullmatch(row["label"]))

    def values(row):
        return PARENTHESES.sub(" ", row["text"]).strip()
    named = sum(map(names_group, rows))
    table = 2 * named > len(rows) or bool(rows and TABLE_HEADING.fullmatch(rows[0]["label"]))
    # Two columns are ambiguous: "Frontend   React" or "Java   Spring". Any list or group name settles it.
    pairs_are_groups = named or any(LISTED.search(values(row)) for row in rows)

    def is_skill(row):
        return not (table or names_group(row)) and (re.search(r"\s{2,}", values(row)) or not pairs_are_groups)
    return [item["label"] if item["type"] == "row" and is_skill(item) else "" for item in items]


def suggest(registry):
    """Return {"roles", "skills"}; an unusual layout gives short lists, never an error."""
    roles, abilities = [], []
    for source in (registry or {}).get("sources", []):
        for index, section in enumerate(sections(source.get("excerpts", []))):
            title, items = section["title"], section["items"]
            if SKILL_SECTION.search(title) and not SOFT_SKILLS.search(title):
                for position, (item, label) in enumerate(zip(items, skill_labels(items))):
                    abilities += skills(label)
                    # Skip a table's heading row, such as "Category | Technologies".
                    if not (position == 0 and TABLE_HEADING.fullmatch(item.get("label", ""))):
                        abilities += skills(item["text"])
            elif WORK_SECTION.search(title) or (index == 0 and title == "Name and contact"):
                for item in items:
                    if item["type"] != "bullet":
                        roles += titles(item.get("label", "")) + titles(item["text"])
    return {"roles": unique(roles, MAX_ROLES), "skills": unique(abilities, MAX_SKILLS)}
