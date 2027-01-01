"""Group extracted résumé text into readable sections without dropping any words."""
import re

QUALIFIER = r"(?:professional|technical|work|key|core|career|personal|selected|academic|relevant|ai|additional)"
TOPIC = (r"(?:summary|profile|objective|about(?: me)?|skills|competencies|expertise|experience|employment|"
         r"projects|education|qualifications|certifications?|licenses|publications|awards|achievements|"
         r"languages|volunteering|interests|hobbies|references|declaration|contact|personal details|strengths)")
HEADING = re.compile(rf"(?:{QUALIFIER}\s+)*(?:{TOPIC}(?:\s*(?:&|and|,|/)\s*(?:{QUALIFIER}\s+)*{TOPIC})*"
                     r"(?:\s+(?:handled|history|summary|details|information|overview))?"
                     r"|responsibilities handled|work history)\s*:?", re.I)
INVISIBLE = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
BULLET = re.compile(r"(?:[●•▪◦‣○■□·∙\uf0b7\uf0a7]\s*|[-–*]\s+)(?=\S)")
COLUMNS = re.compile(r"(\S.*?)\s{3,}(\S.*)")
# "Methodologies: Agile, Scrum" starts a new line of its own, however long the line before it is.
LABELLED = re.compile(r"[A-Z][\w ,/&+-]{1,40}: \S")
# pdftotext wraps long paragraphs; a shorter line is treated as complete.
WRAPPED_WIDTH = 80


def capital_heading(line):
    """An unfamiliar title, trusted only where known titles are also written in capitals."""
    return line.isupper() and 2 <= len(line.split()) <= 6 and not re.search(r"[\d|,:;@()]|\s{3,}", line)


def joined(text, line):
    # A word split at its hyphen continues without a space.
    return text + line if re.search(r"[^\W\d_]-$", text) and line[0].islower() else f"{text} {line}"


def sections(excerpts):
    """Return [{"title", "items"}]; an item is a bullet, a label/value row or plain text."""
    result = [{"title": "Name and contact", "items": []}]
    capitals = False
    for excerpt in excerpts:
        paged = excerpt["location"].startswith("page ")
        previous_length, first = 0, True
        for raw in excerpt["text"].splitlines():
            raw = INVISIBLE.sub("", raw).expandtabs()
            line = raw.strip()
            if not line:
                previous_length = 0
                continue
            indent = len(raw) - len(raw.lstrip())
            items = result[-1]["items"]
            last = items[-1] if items else None
            bullet, columns = BULLET.match(line), COLUMNS.fullmatch(line)
            known = HEADING.fullmatch(line)
            if known or (capitals and capital_heading(line)):
                capitals = capitals or line.isupper()
                result.append({"title": line.rstrip(" :"), "items": []})
            elif bullet:
                items.append({"type": "bullet", "text": line[bullet.end():], "indent": indent})
            elif columns and paged:
                items.append({"type": "row", "label": columns[1], "text": columns[2], "indent": indent})
            elif paged and last and len(result) > 1 and not LABELLED.match(line) and (
                    # The first line of a page has lost its indentation.
                    (first and last["type"] != "text" and not last["text"].endswith((".", "!", "?", ")"))) or
                    (not first and last["type"] == "bullet" and indent > last["indent"] and
                     not (last.get("split") and last["text"].endswith("."))) or
                    (not first and last["type"] == "row" and indent > last["indent"] + 8) or
                    (last["type"] == "text" and previous_length >= WRAPPED_WIDTH)):
                last["text"] = joined(last["text"], line)
                if first:  # Indentation differs between pages, so stop comparing with the old one.
                    last.update(indent=0, split=True)
            else:
                items.append({"type": "text", "text": line, "indent": indent})
            previous_length, first = len(line), False
    for section in result:
        for item in section["items"]:
            del item["indent"]
            item.pop("split", None)
    return [section for index, section in enumerate(result) if index or section["items"]]
