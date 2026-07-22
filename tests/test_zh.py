import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import zh


def test_resolve_homophone_clarification():
    # the reported bug: typed 楊, clarified 海洋的洋 -> should become 洋
    assert zh.resolve_annotations("第13筆改成小楊教練(海洋的洋)") == "第13筆改成小洋教練"
    assert zh.resolve_annotations("小羊(海洋的洋)") == "小洋"


def test_resolve_keeps_non_clarification_parens():
    # (下午) is not a "○的X" clarification -> left for the LLM, not stripped
    assert zh.resolve_annotations("7點(下午)") == "7點(下午)"


def test_resolve_multiple_in_one_paren():
    assert zh.resolve_annotations("小楊(大小的小,海洋的洋)") == "小洋"  # 小 no homophone change, 楊->洋


def test_resolve_noop_without_clarification():
    assert zh.resolve_annotations("第3筆改成晚上七點") == "第3筆改成晚上七點"


def test_resolve_non_homophone_keeps_hint_for_llm():
    # 渼(měi) is NOT a homophone of 洋(yáng) -> can't substitute deterministically,
    # but the clarification must survive as an explicit directive, not be dropped
    out = zh.resolve_annotations("小渼(海洋的洋)")
    assert "正確用字：洋" in out and "渼" in out


def test_to_traditional_still_works():
    if zh._engine() is not None:
        assert zh.to_traditional("畢业典礼") == "畢業典禮"
