import unittest

from longform_system.title_system import build_title_package, clean_title


def test_title_package_is_neutral_and_has_sources():
    plan = {
        "theme": "대통령실 인사와 안보 현안",
        "chapters": [{
            "headline": "대통령비서실장 사의 표명과 후속 인선",
            "sources": [{"name": "공식 발표", "url": "https://example.com/source"}],
        }],
    }
    package = build_title_package(plan)
    assert len(package.title) <= 55
    assert "충격" not in package.title
    assert "https://example.com/source" in package.description
    assert package.candidates[0].score >= package.candidates[-1].score


class CleanTitle(unittest.TestCase):
    def test_a_closing_bracket_without_an_opener_gets_its_opener_back(self):
        # the live title of 2026-12-02 read "5분 브리핑] 여야, ..."
        self.assertEqual(clean_title("5분 브리핑] 여야, 내년 예산 4조1천억 순증"), "[5분 브리핑] 여야, 내년 예산 4조1천억 순증")

    def test_balanced_titles_and_quotes_are_left_alone(self):
        self.assertEqual(clean_title('"[5분 브리핑] 예산안 처리(종합)"'), "[5분 브리핑] 예산안 처리(종합)")
        self.assertEqual(clean_title("**5분 브리핑: 예산안 처리**"), "5분 브리핑: 예산안 처리")

    def test_a_late_stray_closer_or_any_stray_opener_is_dropped(self):
        self.assertEqual(clean_title("예산안 처리를 두고 여야가 엇갈린 이유와 쟁점 정리] 5분"), "예산안 처리를 두고 여야가 엇갈린 이유와 쟁점 정리 5분")
        self.assertEqual(clean_title("[5분 브리핑 예산안 처리"), "5분 브리핑 예산안 처리")
        self.assertEqual(clean_title("5분 브리핑 예산안) 처리"), "5분 브리핑 예산안 처리")
