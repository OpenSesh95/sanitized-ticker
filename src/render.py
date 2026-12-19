#!/usr/bin/env python3
"""Render the sanitized view.json as one static HTML page.

The renderer only ever sees the materialized view — it has no
access to raw events, so nothing unsanitized can reach the page
through it. Every interpolated value is HTML-escaped.
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

CSS = (
    "body{font-family:ui-monospace,monospace;background:#090d13;color:#dce9f4}"
    ".wrap{max-width:1180px;margin:auto;padding:26px}"
    ".metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px}"
    ".card{background:#111923;border:1px solid #344d67;border-left:3px solid #46c8ba;padding:15px}"
    ".value{font-size:29px;font-weight:700;color:#7fe0d2}"
    ".muted{color:#9eafc1}.section{margin-top:25px}"
    "table{width:100%;border-collapse:collapse}"
    "td,th{text-align:left;padding:9px;border-bottom:1px solid #27394d}"
    ".status{font-weight:700;color:#ffce72}"
    ".age{padding:10px 13px;border:1px solid #42536a;border-radius:8px;display:inline-block}"
    ".stale{color:#ff8a78;border-color:#a84942}.fresh{color:#8fe0b0}"
    ".foot{margin-top:22px;line-height:1.65}"
    "h1{font-size:25px}h2{font-size:15px;letter-spacing:.08em;text-transform:uppercase}"
    "@media(max-width:650px){.wrap{padding:16px}table{font-size:12px}td,th{padding:7px}}"
)


def esc(v):
    return html.escape(str(v), quote=True)


def metrics(view):
    s, u = view["scale"], view["usage"]
    items = [
        ("Events · trailing window", s["events_trailing_window"],
         f"distinct events · {s['window_hours']}h window · excluded sources dropped"),
        ("Events · today", s["events_today"], "distinct events · UTC calendar day"),
        ("Active sources", s["active_sources"], "distinct source labels · trailing window"),
        ("Active categories", s["active_categories"], "distinct categories · trailing window"),
        ("Metered events", u["metered_events"], "events carrying usage units"),
        ("Units in", u["units_in_trailing_window"], "summed usage · trailing window"),
        ("Units out", u["units_out_trailing_window"], "summed usage · trailing window"),
    ]
    return "\n".join(
        f'<article class="card"><div class="muted">{esc(k)}</div>'
        f'<div class="value">{esc(v)}</div>'
        f'<div class="muted">{esc(b)}</div></article>'
        for k, v, b in items)


def group_rows(view):
    out = []
    for name, group in view.get("groups", {}).items():
        if group["status"] == "COVERED":
            detail = (f'{esc(group["events"])} events · '
                      f'{round(group["share_of_classified"] * 100)}% '
                      "of classified events")
        else:
            detail = f'{esc(group["status"])} · {esc(group.get("statement", ""))}'
        out.append(
            f'<tr><td>{esc(name)}</td><td class="status">'
            f'{esc(group["status"])}</td><td>{detail}</td>'
            "<td>event stream category · trailing window</td></tr>")
        line = group.get("external_line")
        if line:
            out.append(
                f'<tr><td>{esc(name)} · external</td><td>EXTERNAL LINE</td>'
                f'<td>{esc(line["text"])}</td>'
                f'<td>{esc(line["source"])} · as of {esc(line["as_of"])}'
                f' · {esc(line["grain"])}</td></tr>')
    cov = view.get("group_coverage", {})
    out.append(
        "<tr><td>Unclassified</td><td>SEPARATE POPULATION</td>"
        f'<td>{esc(cov.get("unclassified_events"))} · '
        f'{esc(cov.get("unclassified_share"))} share of all events</td>'
        "<td>no category · trailing window</td></tr>")
    return "\n".join(out)


def render(view) -> str:
    data = json.dumps(view, ensure_ascii=False, separators=(",", ":"))
    data = data.replace("</", "<\\/")
    rates = "".join(
        f'<tr><td>{esc(k)} UTC</td><td>{esc(v)}</td>'
        "<td>distinct events per hour · trailing 24h</td></tr>"
        for k, v in view.get("event_rates_per_hour", {}).items())
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Operations Ticker</title><style>*{{box-sizing:border-box}}{CSS}</style>
</head><body><main class="wrap"><header><h1>Operations Ticker</h1>
<p class="muted">Materialized at <time>{esc(view['as_of'])}</time> UTC ·
aggregate counters only</p>
<div id="age" class="age" aria-live="polite">Refresh age calculating…</div>
</header>
<section class="section"><h2>Metrics</h2>
<div class="metrics">{metrics(view)}</div></section>
<section class="section"><h2>Group coverage</h2>
<p class="muted">Coverage threshold:
{esc(view.get('group_coverage', {}).get('threshold'))} classified events.
External lines keep their own source, as-of date, and grain — the two
bases are never blended.</p>
<table><thead><tr><th>Group</th><th>Status</th><th>Value / finding</th>
<th>Source and basis</th></tr></thead>
<tbody>{group_rows(view)}</tbody></table></section>
<section class="section"><h2>Event rates · last 24 materialized UTC hours</h2>
<table><tbody>{rates}</tbody></table></section>
<footer class="foot muted">{esc(view.get('sanitization', ''))}<br>
{esc(view.get('exclusions', ''))}</footer></main>
<script type="application/json" id="ticker-data">{data}</script>
<script>(()=>{{const stamp=Date.parse(document.querySelector('time').textContent);
const el=document.getElementById('age');
function tick(){{const ms=Math.max(0,Date.now()-stamp),h=Math.floor(ms/3600000),
m=Math.floor(ms%3600000/60000);const stale=ms>7200000;
el.className='age '+(stale?'stale':'fresh');
el.textContent='Refresh age · '+h+'h '+m+'m · '+
(stale?'STALE (over 2h)':'within 2h');}}
tick();setInterval(tick,60000);}})();</script></body></html>
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input", default="view.json")
    ap.add_argument("--output", default="index.html")
    args = ap.parse_args(argv)
    view = json.loads(Path(args.input).read_text())
    Path(args.output).write_text(render(view))
    print(args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
