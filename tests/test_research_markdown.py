import pytest

from dashboard.research_markdown import MarkdownError, render_markdown


def test_markdown_escapes_and_rejects_html():
    html = render_markdown("A **bold** line and a [link](https://example.com).")
    assert "<strong>bold</strong>" in html
    assert "<script>" not in render_markdown("plain")
    with pytest.raises(MarkdownError):
        render_markdown("<script>alert(1)</script>")


def test_markdown_allows_only_safe_hrefs():
    assert 'href="https://example.com"' in render_markdown("[ok](https://example.com)")
    assert 'href="http://example.com"' in render_markdown("[ok](http://example.com)")
    assert 'href="#note"' in render_markdown("[ok](#note)")
    assert 'href="../library.html"' in render_markdown("[ok](../library.html)")
    assert 'href="book/the-report-on-unidentified-flying-objects.html#top"' in render_markdown(
        "[ok](book/the-report-on-unidentified-flying-objects.html#top)"
    )
    for href in (
        "data:text/html,hi.html",
        "javascript:alert(1)",
        "javascript:alert(1).html",
        "ftp://example.com/file.html",
    ):
        with pytest.raises(MarkdownError, match="unsupported link"):
            render_markdown(f"[bad]({href})")
