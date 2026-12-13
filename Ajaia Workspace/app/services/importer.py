import html
import io
import re
from pathlib import Path

import bleach
from bleach.css_sanitizer import CSSSanitizer
import docx
import markdown

ALLOWED_EXTENSIONS = {".txt", ".md", ".docx"}
MAX_FILE_SIZE = 5 * 1024 * 1024  # 5 MB

ALLOWED_TAGS = [
    "p",
    "br",
    "span",
    "strong",
    "b",
    "em",
    "i",
    "u",
    "s",
    "sub",
    "sup",
    "h1",
    "h2",
    "h3",
    "ul",
    "ol",
    "li",
    "blockquote",
    "code",
    "pre",
]

_CSS_SANITIZER = CSSSanitizer(
    allowed_css_properties=["color", "background-color", "font-size", "font-family", "text-align"]
)


def sanitize_html(raw_html: str) -> str:
    """Strip unsafe tags/scripts and return Quill-safe HTML."""
    without_scripts = re.sub(
        r"<(script|style)\b[^>]*>.*?</\1>",
        "",
        raw_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return bleach.clean(
        without_scripts,
        tags=ALLOWED_TAGS,
        attributes={"*": ["style"]},
        css_sanitizer=_CSS_SANITIZER,
        strip=True,
    ).strip()


def derive_title(filename: str | None) -> str:
    """Safely derive a document title from an uploaded filename."""
    if not filename:
        return "Imported Document"
    safe_name = Path(filename).name
    stem = Path(safe_name).stem.strip()
    if not stem:
        return "Imported Document"
    return stem[:200]


def _txt_to_html(data: bytes) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("TXT file must be valid UTF-8 text.") from exc

    if not text.strip():
        raise ValueError("Uploaded file is empty.")

    paragraphs = re.split(r"\r?\n\s*\r?\n", text.strip())
    html_parts = []
    for para in paragraphs:
        escaped = html.escape(para.strip()).replace("\r\n", "<br>").replace("\n", "<br>")
        if escaped:
            html_parts.append(f"<p>{escaped}</p>")
    return "".join(html_parts)


def _md_to_html(data: bytes) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Markdown file must be valid UTF-8 text.") from exc

    if not text.strip():
        raise ValueError("Uploaded file is empty.")

    return markdown.markdown(text, extensions=["extra", "sane_lists"])


def _docx_runs_to_html(paragraph: docx.text.paragraph.Paragraph) -> str:
    parts: list[str] = []
    for run in paragraph.runs:
        text = html.escape(run.text)
        if not text:
            continue
        if run.bold:
            text = f"<strong>{text}</strong>"
        if run.italic:
            text = f"<em>{text}</em>"
        parts.append(text)
    if not parts and paragraph.text:
        return html.escape(paragraph.text)
    return "".join(parts)


def _docx_to_html(data: bytes) -> str:
    try:
        doc = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ValueError("Malformed or unreadable DOCX file.") from exc

    html_parts: list[str] = []
    list_tag: str | None = None

    def close_list() -> None:
        nonlocal list_tag
        if list_tag is not None:
            html_parts.append(f"</{list_tag}>")
            list_tag = None

    for para in doc.paragraphs:
        inner = _docx_runs_to_html(para).strip()
        if not inner:
            continue

        style_name = (para.style.name if para.style else "") or ""
        lower_style = style_name.lower()

        if "list bullet" in lower_style:
            if list_tag != "ul":
                close_list()
                list_tag = "ul"
                html_parts.append("<ul>")
            html_parts.append(f"<li>{inner}</li>")
        elif "list number" in lower_style:
            if list_tag != "ol":
                close_list()
                list_tag = "ol"
                html_parts.append("<ol>")
            html_parts.append(f"<li>{inner}</li>")
        else:
            close_list()
            if lower_style.startswith("heading 1"):
                html_parts.append(f"<h1>{inner}</h1>")
            elif lower_style.startswith("heading 2"):
                html_parts.append(f"<h2>{inner}</h2>")
            elif lower_style.startswith("heading 3"):
                html_parts.append(f"<h3>{inner}</h3>")
            else:
                html_parts.append(f"<p>{inner}</p>")

    close_list()
    if not html_parts:
        raise ValueError("DOCX file contains no readable text.")
    return "".join(html_parts)


def extract_html_from_upload(filename: str | None, data: bytes) -> tuple[str, str]:
    """Validate an uploaded file and convert it to (title, sanitized_html)."""
    if not filename:
        raise ValueError("No file selected.")

    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError("Unsupported file type. Allowed formats: .txt, .md, .docx.")

    if len(data) == 0:
        raise ValueError("Uploaded file is empty.")
    if len(data) > MAX_FILE_SIZE:
        raise ValueError("File exceeds the 5 MB maximum size limit.")

    if ext == ".txt":
        raw_html = _txt_to_html(data)
    elif ext == ".md":
        raw_html = _md_to_html(data)
    else:
        raw_html = _docx_to_html(data)

    clean_html = sanitize_html(raw_html)
    if not clean_html:
        raise ValueError("Uploaded file contains no valid content.")

    return derive_title(filename), clean_html
