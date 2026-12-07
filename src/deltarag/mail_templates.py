"""English SMTP bodies for test, verification, reset, and invite mail.

Layouts use inline CSS only. There are no remote images or webfonts, so a
client that refuses external content still shows the message.
"""

from __future__ import annotations

import html

_FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
_MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"

# Daylight surfaces from the product: white card, dark title, gray type, green status.
_CANVAS = "#f6f7f8"
_CARD = "#ffffff"
_INK = "#1c1e24"
_BODY = "#5c616b"
_MUTED = "#8b9099"
_LINE = "#e6e8ec"
_GREEN_BG = "#e7f5ee"
_GREEN = "#1b7a4d"

_PAGE = f"margin:0;padding:0;background:{_CANVAS};-webkit-text-size-adjust:100%;"
_CARD_BOX = (
    f"max-width:480px;width:100%;background:{_CARD};border:1px solid {_LINE};border-radius:12px;"
)
_BRAND = f"padding:22px 20px 0;font-family:{_FONT};font-size:12px;line-height:1.4;color:{_MUTED};"
_STATUS = (
    f"display:inline-block;padding:3px 8px;border-radius:999px;background:{_GREEN_BG};"
    f"color:{_GREEN};font-family:{_FONT};font-size:12px;line-height:1.4;font-weight:600;"
)
_HEADING = (
    f"padding:12px 20px 0;font-family:{_FONT};font-size:22px;"
    f"line-height:1.3;font-weight:600;color:{_INK};"
)
_COPY = (
    f"padding:12px 20px 0;font-family:{_FONT};font-size:15px;"
    f"line-height:1.6;color:{_BODY};word-break:break-word;"
)
_NOTE = (
    f"padding:8px 20px 22px;font-family:{_FONT};font-size:12px;"
    f"line-height:1.5;color:{_MUTED};word-break:break-word;"
)
_FOOTER = (
    f"max-width:480px;margin:14px 0 0;padding:0 4px;font-family:{_FONT};"
    f"font-size:12px;line-height:1.5;color:{_MUTED};"
)


def _esc(value: str) -> str:
    return html.escape(value, quote=True)


def _document(
    *,
    title: str,
    status: str,
    heading: str,
    body: str,
    extra: str,
    footer: str,
) -> str:
    footer_html = f'<p style="{_FOOTER}">{_esc(footer)}</p>' if footer else ""
    rows = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="color-scheme" content="light">',
        '<meta name="supported-color-schemes" content="light">',
        f"<title>{_esc(title)}</title>",
        "</head>",
        f'<body style="{_PAGE}">',
        (
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="background:{_CANVAS};">'
        ),
        f'<tr><td align="center" style="padding:28px 16px;{_PAGE}">',
        (
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="{_CARD_BOX}">'
        ),
        f'<tr><td style="{_BRAND}">DeltaRAG</td></tr>',
        (
            '<tr><td style="padding:10px 20px 0;">'
            f'<span style="{_STATUS}">{_esc(status)}</span></td></tr>'
        ),
        f'<tr><td style="{_HEADING}">{_esc(heading)}</td></tr>',
        f'<tr><td style="{_COPY}">{body}</td></tr>',
        extra,
        "</table>",
        footer_html,
        "</td></tr></table>",
        "</body>",
        "</html>",
    ]
    return "\n".join(row for row in rows if row)


def _button(href: str, label: str) -> str:
    label_html = _esc(label)
    return (
        '<tr><td style="padding:20px 20px 4px;">'
        '<table role="presentation" cellpadding="0" cellspacing="0"><tr>'
        f'<td bgcolor="{_INK}" style="border-radius:8px;">'
        f'<a href="{href}" style="display:inline-block;padding:14px 20px;font-family:{_FONT};'
        "font-size:15px;line-height:20px;font-weight:600;color:#ffffff;"
        f'text-decoration:none;">{label_html}</a>'
        "</td></tr></table></td></tr>"
    )


def _link_note(href: str) -> str:
    return (
        f'<tr><td style="{_NOTE}">If the button does not work, paste this link into your browser:'
        f'<br><span style="color:{_BODY};word-break:break-all;">{href}</span></td></tr>'
    )


def _code_block(code: str) -> str:
    return (
        '<tr><td style="padding:18px 20px 4px;">'
        f'<span style="display:inline-block;padding:10px 16px 10px 14px;border:1px solid {_LINE};'
        f"border-radius:8px;background:{_CANVAS};font-family:{_MONO};font-size:22px;"
        f'line-height:1.3;color:{_INK};">{code}</span>'
        "</td></tr>"
    )


def render_smtp_test_email(*, studio_url: str) -> tuple[str, str, str]:
    subject = "DeltaRAG SMTP test"
    message = "DeltaRAG delivered this test message using the SMTP settings you entered."
    text = f"{message}\n\nOpen DeltaRAG Studio: {studio_url}\n"
    url = _esc(studio_url)
    html_body = _document(
        title=subject,
        status="Test message",
        heading="SMTP delivery works",
        body=message,
        extra=_button(url, "Open DeltaRAG Studio") + _link_note(url),
        footer="You can return to Settings to save your SMTP configuration.",
    )
    return subject, text, html_body


def render_verification_email(*, username: str, verify_url: str) -> tuple[str, str, str]:
    safe_name = username.strip() or "there"
    subject = "Confirm your email for DeltaRAG"
    text = (
        f"Hi {safe_name},\n\n"
        "Confirm your email address to finish creating your DeltaRAG account.\n\n"
        f"{verify_url}\n\n"
        "This link expires in 24 hours. If you did not create an account, you can ignore this message.\n"
    )
    url = _esc(verify_url)
    html_body = _document(
        title=subject,
        status="Expires in 24 hours",
        heading="Confirm your email",
        body=(
            f"Hi {_esc(safe_name)}, use the button below to verify this address and "
            "activate your account. The link expires in 24 hours."
        ),
        extra=_button(url, "Verify email") + _link_note(url),
        footer=(
            "You received this because someone used this address to register for DeltaRAG. "
            "If that was not you, ignore this email."
        ),
    )
    return subject, text, html_body


def render_reset_email(*, username: str, code: str) -> tuple[str, str, str]:
    safe_name = username.strip() or "there"
    subject = "Your DeltaRAG sign-in code"
    text = (
        f"Hi {safe_name},\n\n"
        f"Your DeltaRAG code is {code}. It expires in 10 minutes.\n\n"
        "If you did not ask to reset your password, you can ignore this message.\n"
    )
    html_body = _document(
        title=subject,
        status="Expires in 10 minutes",
        heading="Reset your password",
        body=(
            f"Hi {_esc(safe_name)}, enter this code to choose a new password or sign in. "
            "It expires in 10 minutes."
        ),
        extra=(
            _code_block(_esc(code))
            + f'<tr><td style="{_NOTE}">If you did not request this code, ignore this email. '
            "Your password will stay the same.</td></tr>"
        ),
        footer="",
    )
    return subject, text, html_body


def render_invite_email(*, workspace: str, invite_url: str, role: str) -> tuple[str, str, str]:
    subject = f"You are invited to {workspace} on DeltaRAG"
    text = (
        f"You have been invited to the {workspace} workspace as {role}.\n\n"
        f"Accept the invitation:\n{invite_url}\n\n"
        "This link expires in 7 days.\n"
    )
    url = _esc(invite_url)
    html_body = _document(
        title=subject,
        status="Expires in 7 days",
        heading=f"Join {workspace}",
        body=(
            "A workspace administrator invited you to join as "
            f'<strong style="color:{_INK};">{_esc(role)}</strong>. '
            "Accept to use the knowledge bases shared with that workspace."
        ),
        extra=_button(url, "Accept invitation") + _link_note(url),
        footer="This link expires in 7 days.",
    )
    return subject, text, html_body
