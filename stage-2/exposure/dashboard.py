"""The dashboard page (DESIGN ADR-17): what the page shows is a pure function of what it is given.

The page is one form.  ``decide`` is the table of ADR-17: from the form the page sent and a test for
"is this the ops token", it says whether the answer shows the closed page, the error or the fleet,
and what the page remembers (``last_open`` and ``kept``).  ``render`` writes the HTML.  Nothing here
reads the state or the clock: the service gives it the fleet to show.

The page has one style sheet and one script, both inline; their digests are computed from the same
text that is rendered and go into the Content-Security-Policy header (``HEADERS``).
"""
from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from html import escape
from typing import Callable, Optional

from .grammar import ECOSYSTEMS
from .schema import DashboardCmd

CLOSED, ERROR, FLEET = "closed", "error", "fleet"
ACCEPTED, REFUSED = "accepted", "refused"
MAX_ROWS = 50

STYLE = (
    "body{font-family:sans-serif;margin:1rem}"
    "form p{display:flex;flex-wrap:wrap;align-items:center;gap:.5rem}"
    "[role=table]{overflow-x:auto;max-width:100%}"
    "[role=rowgroup]{min-height:1.2em}"
    "[role=row]{display:flex;gap:1rem;border-bottom:1px solid #ccc}"
    "[role=cell]{flex:1 1 8rem;min-width:6rem}"
    "[role=alert]{color:#a00;font-weight:bold}"
)

# When the ecosystem changes after an open has been pressed, send the form without a button.  It
# names the select by its id and the hidden field `last_open`; before the first open it does nothing.
SCRIPT = (
    "document.getElementById('ecosystem').addEventListener('change',function(){"
    "var f=this.form,l=f.elements['last_open'];if(l&&l.value!==''){f.submit();}});"
)


def _digest(text: str) -> str:
    """The source expression of a content-security policy for an inline text."""
    return "'sha256-%s'" % base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


POLICY = ("default-src 'none'; style-src %s; script-src %s; form-action 'self'; base-uri 'none'; "
          "frame-ancestors 'none'" % (_digest(STYLE), _digest(SCRIPT)))
HEADERS = (
    ("Content-Type", "text/html; charset=utf-8"),
    ("Cache-Control", "no-store"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Content-Type-Options", "nosniff"),
    ("Content-Security-Policy", POLICY),
)


@dataclass(frozen=True)
class Outcome:
    """What the answer shows (CLOSED, ERROR or FLEET) and what the page remembers."""
    show: str
    last_open: str
    kept: str


def decide(cmd: DashboardCmd, is_ops: Callable[[str], bool]) -> Outcome:
    """The answer to a form (ADR-17).  The fleet is shown only when the token read for this
    request is the ops token: what the page remembers is sent by the client and proves nothing."""
    if cmd.action == "open":
        token = cmd.token.strip(" \t")                  # as the Authorization header is read (Q13, Q48)
        if is_ops(token):
            return Outcome(FLEET, ACCEPTED, token)
        return Outcome(ERROR, REFUSED, token)
    # a refresh, or an ecosystem chosen: the token of the last open is read again
    if cmd.last_open == "":
        return Outcome(CLOSED, "", "")
    if is_ops(cmd.kept):
        if cmd.last_open == REFUSED:
            return Outcome(CLOSED, "", "")              # a refused token has become the ops token (Q62)
        return Outcome(FLEET, ACCEPTED, cmd.kept)
    return Outcome(ERROR, cmd.last_open, cmd.kept)


def closed_page() -> str:
    """The page of GET /dashboard."""
    return render("", "", Outcome(CLOSED, "", ""), None)


_SUMMARY = (("day", "Day"), ("open_exposures", "Open exposures"), ("overdue", "Overdue"),
            ("exploited_open", "Exploited and open"), ("risk", "Risk"))
_ECOSYSTEM_TEXT = {"": "Every ecosystem", "plain": "plain", "wren": "wren", "heron": "heron", "crane": "crane"}


def _e(text: object) -> str:
    return escape(str(text), quote=True)


def _row(record: dict) -> str:
    key = _e("%s/%s" % (record["deployment_id"], record["advisory_id"]))
    state = "exploited" if record["exploited"] else "overdue" if record["overdue"] else "open"
    cells = (("package", "%s %s" % (record["ecosystem"], record["package"])),
             ("version", record["version"]), ("due", record["fix_by"]), ("state", state))
    return '<div role="row" data-testid="exposure-%s">%s</div>' % (
        key, "".join('<div role="cell" data-testid="exposure-%s-%s">%s</div>' % (key, name, _e(value))
                     for name, value in cells))


def render(token: str, ecosystem: str, outcome: Outcome,
           fleet: Optional[tuple[dict, list[dict], bool]]) -> str:
    """The page.  ``token`` and ``ecosystem`` are given back as sent; ``fleet`` is the summary, the
    rows to show and whether more exist, and is given only when ``outcome.show`` is FLEET."""
    options = "".join('<option value="%s"%s>%s</option>' % (value, " selected" if value == ecosystem else "",
                                                          _ECOSYSTEM_TEXT[value])
                      for value in ("",) + ECOSYSTEMS)
    parts = [
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>Exposure dashboard</title><style>%s</style></head><body><h1>Exposure dashboard</h1>" % STYLE,
        '<form method="post" action="/dashboard" accept-charset="utf-8">',
        '<p><label for="token">Ops token</label> '
        '<input type="text" id="token" name="token" data-testid="dashboard-token" autocomplete="off" value="%s">'
        '<button type="submit" name="action" value="open" data-testid="dashboard-open">Open</button>'
        '<button type="submit" name="action" value="refresh" data-testid="dashboard-refresh">Refresh</button></p>'
        % _e(token),
        '<p><label for="ecosystem">Ecosystem</label> '
        '<select id="ecosystem" name="ecosystem" data-testid="exposures-ecosystem">%s</select></p>' % options,
        '<input type="hidden" name="last_open" value="%s"><input type="hidden" name="kept" value="%s">'
        % (_e(outcome.last_open), _e(outcome.kept)),
        "</form>",
    ]
    if outcome.show == ERROR:
        parts.append('<p role="alert" data-testid="dashboard-error">That is not the ops token. '
                     "Type the ops token and press Open.</p>")
    if outcome.show == FLEET and fleet is not None:
        summary, rows, more = fleet
        parts.append("<ul>%s</ul>" % "".join(
            '<li>%s: <span data-testid="summary-%s">%s</span></li>' % (label, name.replace("_", "-"), summary[name])
            for name, label in _SUMMARY))
        parts.append('<div role="table"><div role="rowgroup" data-testid="exposures">%s</div></div>'
                     % "".join(_row(record) for record in rows))
        if more:
            parts.append("<p>The first %d exposures are shown.</p>" % MAX_ROWS)
    parts.append("<script>%s</script></body></html>" % SCRIPT)
    return "".join(parts)
