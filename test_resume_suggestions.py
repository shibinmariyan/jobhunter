import unittest

from resume_suggestions import job_title, skills, suggest


def registry(*pages):
    return {"sources": [{"excerpts": [{"location": f"page {i}", "text": text} for i, text in enumerate(pages, 1)]}]}


class ResumeSuggestionsTests(unittest.TestCase):
    def test_titles_and_skills_come_from_their_own_sections(self):
        result = suggest(registry(
            "Example Candidate\nSummary\nWorked with a Product Manager on Rust services.\n"
            "Technical Skills\n"
            "   Category              Technologies\n"
            "   Frontend              React, JavaScript (ES6+, JSX),Nx\n"
            "   Other                 react; requirement analysis and estimation, a long descriptive phrase here\n"
            "Professional Experience\n"
            "Example Technologies, Sample City - Senior Full Stack Engineer\n"
            "Role 2 : Junior Software Engineer II, Sample Ltd (2019 - 2021)\n"
            "   ● Reported to the Engineering Manager\n"
            "Education\nTeaching Assistant\n"))
        self.assertEqual(result["roles"], ["Full Stack Engineer", "Software Engineer"])
        self.assertEqual(result["skills"], ["React", "JavaScript", "Nx"])

    def test_title_keeps_words_that_change_the_job(self):
        for text, expected in {
                "Senior Accountant": "Accountant", "Senior Manager": "Senior Manager",
                "Lead Generation Specialist": "Lead Generation Specialist", "Lead Data Scientist": "Data Scientist",
                "Registered Nurse": "Registered Nurse", "Sr. Data Analyst Jan 2020 - Present": "Data Analyst",
                "Director of Engineering": None, "worked as an engineer": None, "Example Technologies": None}.items():
            self.assertEqual(job_title(text), expected, text)

    def test_skill_groups_and_empty_input(self):
        self.assertEqual(skills("Languages: Python, C++ and Go, C#"), ["Python", "C#"])
        for empty in (None, {}, registry("Example Candidate")):
            self.assertEqual(suggest(empty), {"roles": [], "skills": []})


if __name__ == "__main__":
    unittest.main()
