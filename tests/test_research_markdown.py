import pytest

from dashboard.research_markdown import MarkdownError, render_markdown


def test_markdown_escapes_and_rejects_html():
    html = render_markdown("A **bold** line and a [link](https://example.com).")
    assert "<strong>bold</strong>" in html
    assert "<script>" not in render_markdown("plain")
    with pytest.raises(MarkdownError):
        render_markdown("<script>alert(1)</script>")
