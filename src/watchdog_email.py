"""Watchdog e-mail in the dashboard's house style.

Palette and type follow web/dashboard.css:
bg #111d20 · panel #172428 · line #304044 · text #f1f0e7 · muted #a1b1b0
accent #e3b47e · blue #86c4d3 · green #bdd59e · Arial, eyebrow caps with a short rule.
Inline styles and tables only, so Gmail, Apple Mail and Outlook render it alike.
The collector never imports this module; only feed_watchdog does.
"""

from html import escape

BG, PANEL, LINE = "#111d20", "#172428", "#304044"
TEXT, MUTED, ACCENT, BLUE, GREEN, RED = "#f1f0e7", "#a1b1b0", "#e3b47e", "#86c4d3", "#bdd59e", "#e0907a"
FONT = "Arial, Helvetica, sans-serif"


def _row(label, value, color=TEXT):
    return (
        f'<tr><td style="padding:9px 0;border-bottom:1px solid {LINE};font:9px/1.4 {FONT};'
        f'letter-spacing:1.8px;text-transform:uppercase;color:{MUTED};width:46%;vertical-align:top">{escape(label)}</td>'
        f'<td style="padding:9px 0;border-bottom:1px solid {LINE};font:14px/1.5 {FONT};color:{color};'
        f'vertical-align:top">{escape(str(value))}</td></tr>'
    )


def render(c):
    stale = c["kind"] == "stale"
    test_tag = " [test]" if c["is_test"] else ""

    if stale:
        subject = f"Espresso readings stopped {c['age']} ago{test_tag}"
        title = "Readings stopped"
        status_color = RED
        lede = f"The last snapshot from the {c['machine']} is {c['age']} old. The collector should publish every five minutes."
    else:
        subject = f"Espresso readings resumed{test_tag}"
        title = "Readings resumed"
        status_color = GREEN
        lede = f"Fresh data is flowing again. The {c['machine']} was quiet from {c['stalled_since_local']} until this check."

    rows = [
        _row("Last reading", f"{c['last_reading_local']}  ·  {c['age']} ago", status_color),
        _row("Checked", c["checked_local"]),
    ]
    if stale:
        rows.append(_row("Stalled since", c["stalled_since_local"]))
        rows.append(_row("Collector", "running, failing" if c["collector_ran"] else "not running", status_color))
    else:
        if c["total_shots"] is not None:
            rows.append(_row("Lifetime shots", f"{c['total_shots']:,}"))
        if c["boiler"] is not None:
            rows.append(_row("Brew boiler", f"{c['boiler']:.0f}°F  ·  steam {str(c['steam']).lower()}"))

    fix_block = ""
    if stale and c["cause"]:
        fix_block = f"""
<tr><td style="padding:22px 0 0 0">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{PANEL};border:1px solid {LINE};border-left:3px solid {ACCENT};border-radius:4px">
    <tr><td style="padding:16px 18px">
      <div style="font:9px/1.4 {FONT};letter-spacing:1.8px;text-transform:uppercase;color:{MUTED};margin-bottom:8px">What happened</div>
      <div style="font:15px/1.5 {FONT};color:{TEXT};margin-bottom:14px">{escape(c['cause'])}</div>
      <div style="font:9px/1.4 {FONT};letter-spacing:1.8px;text-transform:uppercase;color:{MUTED};margin-bottom:8px">What to do</div>
      <div style="font:15px/1.5 {FONT};color:{ACCENT}">{escape(c['fix'])}</div>
      <div style="font:11px/1.5 {FONT};color:{MUTED};margin-top:14px;word-break:break-word">{escape(str(c['detail']))[:400]}</div>
    </td></tr>
  </table>
</td></tr>"""

    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="color-scheme" content="dark"><meta name="supported-color-schemes" content="dark">
<title>{escape(subject)}</title></head>
<body style="margin:0;padding:0;background:{BG}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{BG}">
<tr><td align="center" style="padding:36px 16px">
<table role="presentation" width="560" cellpadding="0" cellspacing="0" style="max-width:560px;width:100%">

<tr><td style="padding-bottom:26px">
  <table role="presentation" cellpadding="0" cellspacing="0"><tr>
    <td style="font:10px/1.5 {FONT};letter-spacing:2px;font-weight:700;color:{TEXT}">
      <span style="color:{ACCENT}">&#9679;</span>&nbsp;&nbsp;ESPRESSO.LEOZH.NET</td>
    <td style="font:10px/1.5 {FONT};letter-spacing:2px;color:{MUTED};padding-left:18px">FEED WATCHDOG</td>
  </tr></table>
</td></tr>

<tr><td>
  <div style="font:9px/1.4 {FONT};letter-spacing:1.8px;text-transform:uppercase;color:{MUTED}">
    <span style="display:inline-block;width:25px;height:1px;background:{ACCENT};vertical-align:middle;margin-right:12px"></span>{'Florence, Italy &middot; Linea Mini' if not stale else 'Linea Mini &middot; Alert'}
  </div>
  <h1 style="margin:14px 0 8px;font:400 40px/1.15 {FONT};letter-spacing:-1.2px;color:{status_color}">{title}</h1>
  <p style="margin:0 0 22px;font:15px/1.6 {FONT};color:{TEXT}">{escape(lede)}</p>
</td></tr>

<tr><td>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{PANEL};border:1px solid {LINE};border-radius:4px">
    <tr><td style="padding:6px 18px 10px">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0">{''.join(rows)}</table>
    </td></tr>
  </table>
</td></tr>
{fix_block}
<tr><td style="padding:26px 0 8px">
  <table role="presentation" cellpadding="0" cellspacing="0"><tr>
    <td style="background:{ACCENT};border-radius:4px"><a href="{c['dashboard_url']}" style="display:inline-block;padding:11px 18px;font:700 11px/1 {FONT};letter-spacing:1.5px;text-transform:uppercase;color:{BG};text-decoration:none">Open dashboard</a></td>
    <td style="padding-left:12px;border:1px solid {LINE};border-radius:4px"><a href="{c['logs_url']}" style="display:inline-block;padding:10px 16px;font:11px/1 {FONT};letter-spacing:1.5px;text-transform:uppercase;color:{MUTED};text-decoration:none">Collector log</a></td>
  </tr></table>
</td></tr>

<tr><td style="padding-top:28px;border-top:1px solid {LINE};margin-top:20px">
  <p style="margin:18px 0 0;font:11px/1.6 {FONT};color:{MUTED}">
    Checks every 15 minutes. Alerts after {c['stale_after_minutes']} minutes without a new snapshot, reminds every {c['remind_every_hours']} hours while stalled, and sends one note when readings resume.{' This is a sample message you asked for; no state was changed.' if c['is_test'] else ''}
  </p>
</td></tr>

</table></td></tr></table>
</body></html>"""

    text_lines = [
        f"espresso.leozh.net - feed watchdog", "",
        title.upper(), lede, "",
        f"Last reading : {c['last_reading_local']} ({c['age']} ago)",
        f"Checked      : {c['checked_local']}",
    ]
    if stale:
        text_lines += [f"Stalled since: {c['stalled_since_local']}",
                       f"Collector    : {'running, failing' if c['collector_ran'] else 'not running'}", ""]
        if c["cause"]:
            text_lines += [f"What happened: {c['cause']}", f"What to do   : {c['fix']}", f"Detail       : {c['detail']}", ""]
    text_lines += [f"Dashboard: {c['dashboard_url']}", f"Collector log: {c['logs_url']}"]
    return subject, html, "\n".join(text_lines)
