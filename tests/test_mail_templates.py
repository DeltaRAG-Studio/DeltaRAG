"""Offline checks for SMTP HTML and plain-text bodies. No message is sent."""

from __future__ import annotations

from email.message import EmailMessage

from deltarag import identity
from deltarag.mail_templates import (
    render_invite_email,
    render_reset_email,
    render_verification_email,
)


def _alternative(text: str, html: str) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = "offline"
    message.set_content(text)
    message.add_alternative(html, subtype="html")
    return message


def _assert_readable_shell(html: str, *, status: str) -> None:
    lowered = html.lower()
    assert "<img" not in lowered
    assert "background-image" not in lowered
    assert "url(" not in lowered
    assert "@import" not in lowered
    assert "cid:" not in lowered
    assert 'style="' in html
    assert "background:#ffffff" in html
    assert "color:#1c1e24" in html
    assert "color:#5c616b" in html
    assert "color:#1b7a4d" in html
    assert "max-width:480px" in html
    assert status in html
    assert "<!DOCTYPE html>" in html
    assert 'name="viewport"' in html


def _assert_mime(text: str, html: str) -> None:
    message = _alternative(text, html)
    assert message.get_content_type() == "multipart/alternative"
    plain = message.get_body(preferencelist=("plain",))
    rich = message.get_body(preferencelist=("html",))
    assert plain is not None and rich is not None
    assert plain.get_content_type() == "text/plain"
    assert rich.get_content_type() == "text/html"
    assert plain.get_content() == text
    # EmailMessage terminates the HTML part with a newline. The body is otherwise unchanged.
    assert rich.get_content().removesuffix("\n") == html


def test_templates_stay_on_the_identity_import_path() -> None:
    assert identity.render_verification_email is render_verification_email
    assert identity.render_reset_email is render_reset_email
    assert identity.render_invite_email is render_invite_email


def test_verification_html_escapes_dynamic_text_and_keeps_plain_copy() -> None:
    name = 'Ada <b>& "Q"'
    url = 'https://deltarag.example/login?verify=a&b="c"'
    subject, text, html = render_verification_email(username=f"  {name}  ", verify_url=url)

    assert subject == "Confirm your email for DeltaRAG"
    assert f"Hi {name}," in text
    assert url in text
    assert "This link expires in 24 hours." in text
    assert "If you did not create an account, you can ignore this message." in text
    assert "&lt;" not in text

    assert "Verify email" in html
    assert "Hi Ada &lt;b&gt;&amp; &quot;Q&quot;," in html
    assert 'href="https://deltarag.example/login?verify=a&amp;b=&quot;c&quot;"' in html
    assert url not in html
    assert "<b>" not in html
    _assert_readable_shell(html, status="Expires in 24 hours")
    _assert_mime(text, html)


def test_reset_code_is_visible_in_text_and_escaped_in_html() -> None:
    code = '9<9>&"'
    subject, text, html = render_reset_email(username="  ", code=code)

    assert subject == "Your DeltaRAG sign-in code"
    assert "Hi there," in text
    assert f"Your DeltaRAG code is {code}." in text
    assert "It expires in 10 minutes." in text
    assert "If you did not ask to reset your password, you can ignore this message." in text
    assert "9&lt;9&gt;&amp;&quot;" in html
    assert code not in html
    assert "Your password will stay the same." in html
    _assert_readable_shell(html, status="Expires in 10 minutes")
    _assert_mime(text, html)


def test_invite_escapes_workspace_role_and_link() -> None:
    workspace = "Q&A <Lab>"
    role = "admin<script>"
    url = "https://deltarag.example/invite?token=a&b=1"
    subject, text, html = render_invite_email(workspace=workspace, invite_url=url, role=role)

    assert subject == f"You are invited to {workspace} on DeltaRAG"
    assert f"invited to the {workspace} workspace as {role}." in text
    assert url in text
    assert "This link expires in 7 days." in text
    assert "Join Q&amp;A &lt;Lab&gt;" in html
    assert "<title>You are invited to Q&amp;A &lt;Lab&gt; on DeltaRAG</title>" in html
    assert "<strong" in html and "admin&lt;script&gt;" in html
    assert "<Lab>" not in html
    assert "<script>" not in html
    assert "Accept invitation" in html
    assert "https://deltarag.example/invite?token=a&amp;b=1" in html
    _assert_readable_shell(html, status="Expires in 7 days")
    _assert_mime(text, html)


def test_plain_names_and_codes_round_trip_without_entities() -> None:
    subject, text, html = render_verification_email(
        username="阿达",
        verify_url="https://deltarag.example/login?verify=abc",
    )
    assert subject.startswith("Confirm your email")
    assert "Hi 阿达," in text
    assert "Hi 阿达," in html
    assert "https://deltarag.example/login?verify=abc" in text
    assert "https://deltarag.example/login?verify=abc" in html
