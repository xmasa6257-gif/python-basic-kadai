#!/usr/bin/env python3
"""Stop フック: 会話ログを Obsidian 用 Markdown に書き出し、コミット・プッシュする。

出力先: <リポジトリ>/obsidian/sessions/YYYY-MM-DD_<セッションID先頭8文字>.md
ユーザーと Claude の発言本文を残し、ツール呼び出しは1行の要約にする。
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
OUT_DIR = os.path.join("obsidian", "sessions")


def to_jst(ts):
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(JST)
    except Exception:
        return None


def strip_reminders(text):
    return re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S).strip()


def summarize_tool(block):
    name = block.get("name", "tool")
    inp = block.get("input") or {}
    detail = inp.get("description") or inp.get("file_path") or inp.get("pattern") or ""
    return f"- 🔧 `{name}` {detail}".rstrip()


def render(transcript_path):
    title, session_id, started = None, None, None
    parts = []
    for line in open(transcript_path, encoding="utf-8"):
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = d.get("type")
        if kind == "ai-title":
            title = d.get("aiTitle") or title
            continue
        if kind not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta"):
            continue
        session_id = session_id or d.get("sessionId")
        ts = to_jst(d.get("timestamp", ""))
        started = started or ts
        content = (d.get("message") or {}).get("content")
        if kind == "user":
            if isinstance(content, str):
                text = strip_reminders(content)
            elif isinstance(content, list):
                text = "\n".join(
                    strip_reminders(b.get("text", "")) for b in content if b.get("type") == "text"
                ).strip()
            else:
                text = ""
            if text:
                stamp = ts.strftime("%H:%M") if ts else ""
                parts.append(f"## 🧑 ユーザー {stamp}\n\n{text}\n")
        else:
            for b in content if isinstance(content, list) else []:
                if b.get("type") == "text" and b.get("text", "").strip():
                    parts.append(f"### 🤖 Claude\n\n{b['text'].strip()}\n")
                elif b.get("type") == "tool_use":
                    parts.append(summarize_tool(b) + "\n")
    return title, session_id, started, parts


def main():
    hook = json.load(sys.stdin)
    path = hook.get("transcript_path")
    if not path or not os.path.exists(path):
        return
    title, session_id, started, parts = render(path)
    if not parts:
        return
    session_id = session_id or hook.get("session_id", "unknown")
    started = started or datetime.now(JST)
    repo = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    out_dir = os.path.join(repo, OUT_DIR)
    os.makedirs(out_dir, exist_ok=True)
    fname = f"{started:%Y-%m-%d}_{session_id[:8]}.md"
    out = os.path.join(out_dir, fname)

    front = [
        "---",
        f"title: \"{(title or 'Claude セッション').replace(chr(34), '')}\"",
        f"date: {started:%Y-%m-%d %H:%M}",
        f"session_id: {session_id}",
        "tags: [claude-session]",
        "---",
        "",
        f"# {title or 'Claude セッション'}",
        "",
    ]
    body = "\n".join(front) + "\n" + "\n".join(parts)
    if os.path.exists(out) and open(out, encoding="utf-8").read() == body:
        return
    with open(out, "w", encoding="utf-8") as f:
        f.write(body)

    rel = os.path.join(OUT_DIR, fname)
    git = ["git", "-C", repo]
    try:
        subprocess.run(git + ["add", "--", rel], check=True, capture_output=True, timeout=20)
        subprocess.run(
            git + ["commit", "-q", "-m", f"Save session log {fname}", "--only", "--", rel],
            check=True, capture_output=True, timeout=20,
        )
        branch = subprocess.run(
            git + ["branch", "--show-current"], capture_output=True, text=True, timeout=10
        ).stdout.strip()
        if branch:
            subprocess.run(git + ["push", "-q", "-u", "origin", branch], capture_output=True, timeout=40)
    except Exception as e:  # ログ保存の失敗で作業を止めない
        print(f"session log save: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
