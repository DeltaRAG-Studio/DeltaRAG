from __future__ import annotations

from deltarag.engine.chat_purposes import _build_system_prompt, _parse_purpose_reply
from deltarag.engine.editor_assist import _clean_reply


def test_parse_purpose_reply_handles_think_tags_and_fences() -> None:
    raw = (
        "<think>Let me summarize the topic carefully...</think>\n"
        "```json\n"
        '{"Title": "增量 RAG 检索架构解析。", "followUps": ["1. 如何开启多模态检索？", "2. 增量复用率如何评估？", "3. 支持哪些数据库？"]}\n'
        "```"
    )
    parsed = _parse_purpose_reply(raw, ["title", "follow_ups"])
    assert parsed["title"] == "增量 RAG 检索架构解析"
    assert parsed["follow_ups"] == [
        "如何开启多模态检索？",
        "增量复用率如何评估？",
        "支持哪些数据库？",
    ]


def test_parse_purpose_reply_fallbacks_when_model_skips_json() -> None:
    title_only = _parse_purpose_reply("<think>ok</think>\n标题：「Python 异步爬虫实践」", ["title"])
    assert title_only == {"title": "Python 异步爬虫实践"}

    followups_only = _parse_purpose_reply(
        "- 如何配置重试策略？\n- 如何限制并发数？\n- 如何处理代理超时？",
        ["follow_ups"],
    )
    assert followups_only == {
        "follow_ups": ["如何配置重试策略？", "如何限制并发数？", "如何处理代理超时？"]
    }


def test_build_system_prompt_contains_strict_json_contract() -> None:
    prompt = _build_system_prompt(["title", "follow_ups"])
    assert '"title"' in prompt
    assert '"follow_ups"' in prompt
    assert "raw JSON object" in prompt


def test_editor_assist_clean_reply_strips_think_and_markdown_fences() -> None:
    raw = "<think>rewrite cleanly</think>\n```markdown\n# 标题\n\n正文内容\n```"
    assert _clean_reply(raw) == "# 标题\n\n正文内容"
