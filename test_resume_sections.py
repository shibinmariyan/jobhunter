import unittest

from resume_sections import sections


class ResumeSectionsTests(unittest.TestCase):
    def test_pdf_layout_is_grouped_without_losing_words(self):
        long_line = "Engineer with experience building and maintaining production systems for large teams"
        pages = [
            "Example Candidate\nSummary\n" + long_line + "\nand mentoring.\n"
            "Technical Competencies\n"
            "   Frontend              React, TypeScript,\n"
            "                         Next.js\n"
            "Work Experience\n"
            "   Responsibilities:\n"
            "        ●\u200b   Built services with Node",
            "and PostgreSQL for the\n"
            "      main platform.\n"
            "      ● Reviewed code.\n"
            "Education\n2014-2018",
        ]
        result = sections([{"location": f"page {i}", "text": text} for i, text in enumerate(pages, 1)])
        self.assertEqual([section["title"] for section in result],
                         ["Name and contact", "Summary", "Technical Competencies", "Work Experience", "Education"])
        self.assertEqual(result[1]["items"], [{"type": "text", "text": long_line + " and mentoring."}])
        self.assertEqual(result[2]["items"],
                         [{"type": "row", "label": "Frontend", "text": "React, TypeScript, Next.js"}])
        self.assertEqual(result[3]["items"], [
            {"type": "text", "text": "Responsibilities:"},
            {"type": "bullet", "text": "Built services with Node and PostgreSQL for the main platform."},
            {"type": "bullet", "text": "Reviewed code."}])
        shown = [word for index, section in enumerate(result)
                 for part in ([section["title"]] if index else []) +
                 [item.get("label", "") + " " + item["text"] for item in section["items"]]
                 for word in part.split()]
        self.assertEqual(shown, " ".join(pages).replace("●", "").replace("\u200b", "").split())

    def test_docx_paragraphs_stay_separate_and_unknown_headings_are_kept(self):
        result = sections([{"location": f"paragraph {i}", "text": text}
                           for i, text in enumerate(["Hackathons", "x" * 120, "Won first place"], 1)])
        self.assertEqual(len(result), 1)
        self.assertEqual([item["text"] for item in result[0]["items"]], ["Hackathons", "x" * 120, "Won first place"])


if __name__ == "__main__":
    unittest.main()
