"""Upload-check prefix template validation and rendering."""
import re

from . import intake

PLACEHOLDERS = ("annotator", "date")
_TOKEN_RE = re.compile(r"\{([^{}]*)\}")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SLUG_BAD_RE = re.compile(r"[^a-z0-9._-]+")


class TemplateError(ValueError):
    pass


def annotator_slug(email):
    local = (email or "").split("@")[0].lower()
    slug = _SLUG_BAD_RE.sub("_", local).strip("._-")
    return slug or "annotator"


def validate_prefix_template(template, max_length=512):
    """Validate an upload-check prefix template.

    Requires exactly one ``{annotator}`` and one ``{date}``; rejects path
    traversal, absolute/backslash paths, control chars, unknown/malformed
    placeholders and empty segments.
    """
    if not isinstance(template, str):
        raise TemplateError("Prefix template must be a string")
    template = template.strip()
    if not template:
        raise TemplateError("Prefix template is required")
    if len(template) > max_length:
        raise TemplateError("Prefix template is too long")
    if template.startswith("/") or template.startswith("\\"):
        raise TemplateError("Prefix template must be relative (no leading slash)")
    if "\\" in template:
        raise TemplateError("Prefix template must use forward slashes")
    if any(ord(ch) < 32 for ch in template):
        raise TemplateError("Prefix template contains control characters")
    if ":" in template:
        raise TemplateError("Prefix template must not contain ':'")
    if ".." in template:
        raise TemplateError("Prefix template must not contain '..'")
    # Check braces balance / placeholder names.
    stripped = _TOKEN_RE.sub("", template)
    if "{" in stripped or "}" in stripped:
        raise TemplateError("Prefix template has malformed braces")
    names = _TOKEN_RE.findall(template)
    for name in names:
        if name not in PLACEHOLDERS:
            raise TemplateError(
                "Unknown placeholder '{{{}}}' (allowed: {{annotator}}, {{date}})".format(
                    name
                )
            )
    for required in PLACEHOLDERS:
        if names.count(required) != 1:
            raise TemplateError(
                "Prefix template must contain exactly one {{{}}} placeholder".format(
                    required
                )
            )
    if "//" in template:
        raise TemplateError("Prefix template must not contain '//'")
    body = template[:-1] if template.endswith("/") else template
    if not body:
        raise TemplateError("Prefix template is empty")
    for segment in body.split("/"):
        if segment in ("", ".", ".."):
            raise TemplateError("Prefix template contains an invalid path segment")
    return template


def render_prefix_template(template, email, date):
    validate_prefix_template(template)
    if not _DATE_RE.match(date or ""):
        raise TemplateError("Date must be YYYY-MM-DD")
    slug = annotator_slug(email)
    rendered = template.replace("{annotator}", slug).replace("{date}", date)
    try:
        return intake.validate_prefix(rendered)
    except intake.IntakeError as exc:
        raise TemplateError(str(exc)) from exc
