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

    def test_capital_headings_contact_lines_and_split_words(self):
        long_line = "Delivered production systems in healthcare and finance, and supported them after go-"
        page = ("EXAMPLE CANDIDATE\n" + "Engineer and Architect with a long headline that fills the whole line | Cloud and Data\n"
                "me@example.org | +91 90000 00000\nPROFESSIONAL SUMMARY\n" + long_line + "\nlive.\n"
                "CAREER HIGHLIGHTS\n● Won an award.\nTECHNICAL SKILLS\n"
                "Presales: Requirements discovery, business analysis, estimation, prototyping, client demos\n"
                "Methodologies: Agile, Scrum")
        result = sections([{"location": "page 1", "text": page}])
        self.assertEqual([section["title"] for section in result],
                         ["Name and contact", "PROFESSIONAL SUMMARY", "CAREER HIGHLIGHTS", "TECHNICAL SKILLS"])
        self.assertEqual(len(result[0]["items"]), 3)
        self.assertTrue(result[1]["items"][0]["text"].endswith("after go-live."))
        self.assertEqual(result[3]["items"][1]["text"], "Methodologies: Agile, Scrum")

    def test_capitals_are_not_headings_in_an_ordinary_resume(self):
        result = sections([{"location": "page 1", "text": "Asha Example\nExperience\nACME LABS\n● Built tools."}])
        self.assertEqual([section["title"] for section in result], ["Name and contact", "Experience"])

    def test_docx_paragraphs_stay_separate_and_unknown_headings_are_kept(self):
        result = sections([{"location": f"paragraph {i}", "text": text}
                           for i, text in enumerate(["Hackathons", "x" * 120, "Won first place"], 1)])
        self.assertEqual(len(result), 1)
        self.assertEqual([item["text"] for item in result[0]["items"]], ["Hackathons", "x" * 120, "Won first place"])


if __name__ == "__main__":
    unittest.main()
