"""Markdown rendering and the HTML export."""
import html
import re

def _inline(line):
    """Bold, links and code spans of an already escaped line."""
    codes = []

    def keep(match):
        codes.append(match[1])
        return f"\x00{len(codes) - 1}\x00"

    line = re.sub(r"`([^`\n]+)`", keep, line)
    line = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)", r'<a href="\2">\1</a>', line)
    line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
    return re.sub("\x00(\\d+)\x00", lambda m: f"<code>{codes[int(m[1])]}</code>", line)


def markup(text, web=True):
    """The agent's Markdown as Telegram HTML, or as page HTML when ``web``."""
    out, code = [], None

    def block(lines):
        body = html.escape("\n".join(lines))
        return f'<pre dir="ltr"><code>{body}</code></pre>' if web else f"<pre>{body}</pre>"

    for line in str(text).replace("\x00", "").split("\n"):
        if line.lstrip().startswith("```"):
            if code is None:
                code = []
            else:
                out.append(block(code))
                code = None
            continue
        if code is not None:
            code.append(line)
            continue
        line = html.escape(line)
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.*)$", line)
        if heading:
            title = _inline(heading[1].replace("**", ""))
            out.append(f'<h3 dir="auto">{title}</h3>' if web else f"<b>{title}</b>")
            continue
        line = _inline(re.sub(r"^(\s*)[-*]\s+", r"\1• ", line))
        if web:
            line = f'<div class="line" dir="auto">{line}</div>' if line.strip() else '<div class="gap"></div>'
        out.append(line)
    if code is not None:
        out.append(block(code))
    return ("" if web else "\n").join(out)


PAGE_STYLE = """
::-webkit-scrollbar{width:11px;height:11px}
::-webkit-scrollbar-thumb{background:var(--accent);border:3px solid transparent;background-clip:padding-box;border-radius:99px}
:root{--bg:#07100f;--card:#0f1e1c;--line:#1d3532;--text:#e4f4f0;--muted:#86a5a0;--code:#061110;--accent:#2ee6b6}
:root[data-theme=light]{--bg:#eef3f2;--card:#fff;--line:#d9e4e2;--text:#0f1f1d;--muted:#5b7370;--code:#f0f5f4;--accent:#0f8f78}
*{box-sizing:border-box}
body{margin:0;color:var(--text);font:15px/1.75 Vazirmatn,Inter,"Segoe UI",Tahoma,sans-serif;background:var(--bg);
 background-image:radial-gradient(900px 500px at 15% -10%,#14b89a30,transparent),radial-gradient(800px 500px at 100% 0,#0784a826,transparent);background-attachment:fixed}
main{max-width:860px;margin:0 auto;padding:28px 16px 60px}
header{padding:24px;border-radius:22px;color:#fff;background:linear-gradient(135deg,#064e43,#0f8f78 55%,#0784a8);box-shadow:0 18px 50px #064e4355}
header h1{margin:0;font-size:24px}header p{margin:6px 0 0;opacity:.88}
.bar{position:sticky;top:0;z-index:2;display:flex;gap:8px;padding:12px 0;backdrop-filter:blur(10px)}
.bar input,.bar button{font:inherit;color:var(--text);background:var(--card);border:1px solid var(--line);border-radius:12px;padding:8px 14px}
.bar input{flex:1;min-width:0}.bar button{cursor:pointer}
nav{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:8px}
nav a{color:var(--accent);text-decoration:none;border:1px solid var(--line);border-radius:999px;padding:3px 12px;background:var(--card)}
h2{margin:30px 0 12px;font-size:17px}h2 small{color:var(--muted);font-weight:400;margin:0 8px}
.msg{display:flex;flex-direction:column;align-items:flex-start;margin:14px 0}
.msg[hidden]{display:none}
.msg .who{font-size:12px;color:var(--muted);margin:0 8px 4px}
.bubble{max-width:88%;min-width:0;padding:12px 16px;border-radius:18px;border-top-left-radius:5px;background:var(--card);border:1px solid var(--line);overflow-wrap:anywhere}
.user{align-items:flex-end}
.user .bubble{color:#fff;border:0;border-radius:18px;border-top-right-radius:5px;background:linear-gradient(135deg,#0f766e,#0784a8)}
.system{align-items:center}
.system .bubble{font-size:13px;color:var(--muted);border-style:dashed;border-radius:999px}
.line{white-space:pre-wrap;unicode-bidi:plaintext;text-align:start}.gap{height:10px}
h3{margin:8px 0 4px;font-size:16px}
a{color:var(--accent)}.user a{color:#fff}
code{font-family:"JetBrains Mono",Consolas,monospace;font-size:13px;background:#14b89a2b;padding:1px 5px;border-radius:6px}
pre{position:relative;background:var(--code);color:var(--text);border:1px solid var(--line);border-radius:12px;padding:34px 14px 12px;overflow-x:auto;text-align:left}
pre code{background:none;padding:0}
.copy{position:absolute;top:6px;right:8px;font-size:11px;color:var(--muted);background:none;border:1px solid var(--line);border-radius:8px;cursor:pointer}
footer{margin-top:36px;text-align:center;color:var(--muted);font-size:12px}
"""

PAGE_SCRIPT = """
document.querySelectorAll('time').forEach(t=>t.textContent=new Date(t.dataset.ts*1000).toLocaleString());
document.getElementById('theme').onclick=()=>{const r=document.documentElement;r.dataset.theme=r.dataset.theme==='light'?'dark':'light'};
document.getElementById('search').oninput=e=>{const q=e.target.value.toLowerCase();
document.querySelectorAll('.msg').forEach(m=>m.hidden=!m.textContent.toLowerCase().includes(q))};
document.querySelectorAll('pre').forEach(p=>{const b=document.createElement('button');b.textContent='Copy';b.className='copy';
b.onclick=()=>navigator.clipboard.writeText(p.querySelector('code').textContent).then(()=>b.textContent='Copied');p.appendChild(b)});
"""

_WHO = {"user": "You", "agent": "Railway Agent", "system": "System"}


def page(name, conversations):
    """``conversations`` is a list of (chat, messages)."""
    total = sum(len(rows) for _, rows in conversations)
    index, body = [], []
    for chat, rows in conversations:
        title = html.escape(chat["title"] or "(empty)")
        index.append(f'<a href="#c{chat["id"]}" dir="auto">#{chat["id"]} {title}</a>')
        body.append(f'<h2 id="c{chat["id"]}" dir="auto">{title}'
                    f'<small>{html.escape(chat["project"])} · {html.escape(chat["env"])}</small></h2>')
        for row in rows:
            role = row["role"] if row["role"] in _WHO else "system"
            body.append(f'<div class="msg {role}"><div class="who">{_WHO[role]} · '
                        f'<time data-ts="{int(row["ts"])}"></time></div>'
                        f'<div class="bubble">{markup(row["text"], web=True)}</div></div>')
    nav = f'<nav>{"".join(index)}</nav>' if len(conversations) > 1 else ""
    return ('<!doctype html><html data-theme="dark"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Railway Chat · {html.escape(name)}</title><style>{PAGE_STYLE}</style></head><body><main>'
            f'<header><h1>Railway Agent</h1><p>Account: {html.escape(name)} · '
            f'{len(conversations)} conversations · {total} messages</p></header>'
            '<div class="bar"><input id="search" type="search" placeholder="Search messages…" dir="auto">'
            f'<button id="theme" type="button">Theme</button></div>{nav}{"".join(body)}'
            f'<footer>Exported by WebRailway</footer></main><script>{PAGE_SCRIPT}</script></body></html>')
