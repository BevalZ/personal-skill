#!/usr/bin/env python3
"""Recover visible Codex progress for the launch directory. Python 3.9+, stdlib only."""

import getopt
import hashlib
import json
import os
import re
import sys
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
CWD = Path.cwd().resolve()
THREAD = os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID")
CURRENT = {THREAD, os.environ.get("CODEX_SESSION_ID")}
KEYS = ("goal", "done", "checks", "next")
ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
# Hide whole sensitive lines, even when the value is split into several tokens.
PRIVATE = re.compile(
    r"(?i)(?:\b(?:authorization|bearer|cookie|password|passwd|api[ _-]?key|"
    r"(?:access|refresh|auth|id)[ _-]?token|private[ _-]?key|secret)\b|"
    r"(?:token|password|secret|passwd|api[_-]?key)[\"']?\s*[:=]|"
    r"(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA)[a-z0-9_-]{10,}|"
    r"eyJ[\w-]+\.[\w-]+\.[\w-]+|://[^/\s]+:[^\s/]+@|"
    r"口令|密码|密钥|秘钥|令牌|认证头)"
)
PEM = re.compile(r"-----BEGIN [^-]+-----.*?(?:-----END [^-]+-----|\Z)", re.S)
CONTEXT = ("<environment_context>", "<permissions instructions>", "<turn_aborted>",
           "<subagent_notification>", "<skill>", "# AGENTS.md instructions for ")
HIDDEN = "[疑似涉及凭据，相关行已隐藏]"


def clip(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit * 2 // 3] + " … " + text[-limit // 3:]


def clean(value, limit=1000):
    if not isinstance(value, str):
        return ""
    lines = PEM.sub(HIDDEN, value).splitlines()
    return clip("\n".join(HIDDEN if PRIVATE.search(s) else s for s in lines).strip(), limit)


def message(content):
    if isinstance(content, list):
        content = "\n".join(part["text"] for part in content if isinstance(part, dict)
                            and str(part.get("type")).lower() in ("text", "input_text", "output_text")
                            and isinstance(part.get("text"), str))
    # Replies to an in-session clarification also contain internal transport IDs.
    tag = "send_user_message_question_reply"
    if isinstance(content, str) and content.strip().startswith(f"<{tag}>"):
        try:
            replies = json.loads(content.strip().removeprefix(f"<{tag}>").removesuffix(f"</{tag}>"))
            content = "\n".join(f"{r['question']} → {r['answer']}" for r in replies
                                if isinstance(r, dict) and "question" in r and "answer" in r)
        except (TypeError, ValueError, RecursionError):
            return "[未能解析用户补充答复]"
    if not isinstance(content, str):
        return ""
    # Small messages stay in the bounded window until they are actually used.
    return content.strip() if len(content) <= 2400 else clean(content, 2400)


def visible(entry):
    return {**entry, "text": clean(entry["text"], 2400)}


def timestamp(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError, AttributeError, TypeError):
        return None


def iso(date):
    return date.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse(line):
    try:
        result = json.loads(line)
        if isinstance(result, dict) and isinstance(result.get("payload"), dict):
            return result
    except (ValueError, UnicodeError, RecursionError):
        pass
    return {}


def headers(pattern="rollout-*.jsonl"):
    """Read only the metadata until a thread's directory and owner have matched."""
    for path in (HOME / "sessions").rglob(pattern):
        if path.is_symlink():
            continue
        try:
            with path.open("rb") as f:
                header = f.readline(4 * 1024 * 1024)
                # The repeated instruction text often dwarfs the actual metadata.
                field = b',"base_instructions":{"text":"'
                start = header.find(field)
                if start >= 0:
                    start += len(field)
                    end = header.find(b'","provenance":', start)
                    if end < 0:
                        end = header.find(b'"},"', start)
                    if end >= 0:
                        header = header[:start] + header[end:]
                event = parse(header)
        except OSError:
            continue
        if event.get("type") != "session_meta":
            continue
        meta = event["payload"]
        sid = meta.get("id") or meta.get("session_id")
        if isinstance(sid, str) and ID.fullmatch(sid):
            # A header also contains the full instruction set. Never keep that in the catalog.
            git = meta.get("git")
            yield sid, (path, {
                "cwd": meta.get("cwd"), "primary": primary(meta),
                "creator_user_id": meta.get("creator_user_id"),
                "creator_account_id": meta.get("creator_account_id"),
                "timestamp": meta.get("timestamp"),
                "branch": git.get("branch") if isinstance(git, dict) else None,
            })


def same_directory(meta):
    cwd = meta.get("cwd")
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        return False
    if cwd == str(CWD):
        return True
    try:
        return Path(cwd).resolve() == CWD
    except (OSError, ValueError, RuntimeError):
        return False


def primary(meta):
    source = meta.get("source")
    return (meta.get("thread_source") in (None, "user")
            and source in (None, "cli", "vscode", "exec", "appServer", "app_server")
            and not (meta.get("agent_role") or meta.get("agent_path") or
                     meta.get("attached_thread_parent_id")))


def writer(sid):
    """Codex 0.180 holds a per-thread exclusive flock while the thread is open."""
    try:
        import fcntl
        with (HOME / "thread-writer-locks" / (sid + ".lock")).open("rb") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return "held"
            return "free"
    except (OSError, ImportError):
        return "unknown"


def owner(meta):
    return (meta.get("creator_account_id"), meta.get("creator_user_id"))


def note_dir(meta):
    scope = json.dumps([str(CWD), *owner(meta)]).encode()
    return HOME / "resume-session" / hashlib.sha256(scope).hexdigest()


def note_path(meta, sid):
    return note_dir(meta) / (sid + ".json")


def load_note(path):
    try:
        if path.is_symlink():
            return None
        with path.open("rb") as f:
            data = json.loads(f.read(65536))
        if not isinstance(data, dict) or not timestamp(data.get("saved_at")):
            return None
        result = {k: clean(data[k]) for k in KEYS}
        if not all(result.values()):
            return None
        result["saved_at"] = iso(timestamp(data["saved_at"]))
        if isinstance(data.get("from"), str) and ID.fullmatch(data["from"]):
            result["from"] = data["from"]
        return result
    except (ValueError, OSError, KeyError, RecursionError):
        return None


def save(path, source):
    """Update a single note atomically without touching the workspace or Codex logs."""
    import tempfile

    data = json.loads(sys.stdin.buffer.read(65536))
    if (not isinstance(data, dict) or set(data) != set(KEYS) or
            not all(isinstance(v, str) and v.strip() and len(v) <= 1000 for v in data.values())):
        raise ValueError("请用 JSON 提供 goal、done、checks、next 四个非空字符串，每项最多 1000 字。")
    if any(clean(v) != v.strip().replace("\r\n", "\n") for v in data.values()):
        raise ValueError("摘要疑似含敏感内容，请去掉凭据或具体敏感字段后再保存。")
    record = {**data, "saved_at": iso(datetime.now(timezone.utc))}
    previous = load_note(path)
    source = source or (previous or {}).get("from")
    if source:
        record["from"] = source
    path.parent.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.mkdir(exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write((json.dumps(record, ensure_ascii=False) + "\n").encode())
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        if hasattr(os, "O_DIRECTORY"):
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        Path(name).unlink(missing_ok=True)
    return {"saved": THREAD, "saved_at": record["saved_at"]}


# Only label recognizable, single verification commands. Never replay or print a shell line.
CHECK = re.compile(
    r"^(?:(?:npm|pnpm|yarn|bun)(?: run)? (?:test|build|lint|typecheck|check)|"
    r"cargo (?:test|check|build|clippy)|(?:python3? -m )?(?:pytest|unittest)|"
    r"(?:npx )?(?:vitest|tsc|vue-tsc)|node --test|go test|git diff --check)(?=\s|$)"
)


def check_label(command):
    if isinstance(command, list) and all(isinstance(x, str) for x in command):
        command = command[2] if len(command) == 3 and command[1] in ("-lc", "-c") else " ".join(command)
    if not isinstance(command, str) or re.search(r"[\r\n;&|$()<>]", command):
        return None
    match = CHECK.match(command.strip())
    return match[0] if match else None


class Recent:
    """Keep a small window and exact counts, even if a turn has thousands of messages."""

    def __init__(self, limit):
        self.items = deque(maxlen=limit)
        self.count = 0
        self.first = None
        self.previous = None

    def append(self, entry):
        if self.items:
            previous = self.items[-1]["text"]
            if previous == entry["text"]:
                return
            normalized = clean(entry["text"], 2400)
            if (self.previous or clean(previous, 2400)) == normalized:
                return
            self.previous = normalized
        if not self.count:
            self.first = entry
        self.items.append(entry)
        self.count += 1

    def extend(self, other):
        if not self.count:
            self.first = other.first
        self.items.extend(other.items)
        self.count += other.count


class Turn:
    def __init__(self, history):
        self.users = Recent(history)
        self.fallback = Recent(history)
        self.progress = Recent(history)
        self.files = {}
        self.checks = deque(maxlen=8)
        self.status = "incomplete"

    def merge(self, turn):
        self.users.extend(turn.users if turn.users.count else turn.fallback)
        self.progress.extend(turn.progress)
        self.checks.extend(turn.checks)
        for name in turn.files:
            self.touch(name)
        self.status = turn.status

    def touch(self, name):
        self.files.pop(name, None)
        self.files[name] = None

    def say(self, role, text, phase, at, raw=False):
        if not text:
            return
        entry = {"at": at, "text": text}
        if role == "user":
            if raw and text.startswith(CONTEXT):
                return
            target = self.fallback if raw else self.users
        elif role == "assistant" and phase in (None, "commentary", "final_answer"):
            entry["phase"] = phase or "message"
            target = self.progress
        else:
            return
        target.append(entry)

    def item(self, item, at):
        kind = item.get("type")
        if kind in ("UserMessage", "AgentMessage"):
            role = "user" if kind == "UserMessage" else "assistant"
            self.say(role, message(item.get("content")), item.get("phase"), at)
        elif kind == "FileChange" and item.get("status") == "completed":
            changes = item.get("changes")
            if isinstance(changes, dict):
                for name in changes:
                    path = Path(os.path.abspath(name))
                    if path.is_relative_to(CWD):
                        self.touch(clean(str(path.relative_to(CWD)), 180))
        elif kind == "CommandExecution":
            label = check_label(item.get("command"))
            code = item.get("exit_code")
            if label and isinstance(code, int):
                self.checks.append({"at": at, "command": label, "exit": code})

    def receive(self, kind, p, at):
        event = p.get("type")
        if kind == "response_item":
            if event == "message" and p.get("role") in ("user", "assistant"):
                self.say(p["role"], message(p.get("content")), p.get("phase"), at, raw=True)
        elif kind == "event_msg":
            if event == "item_completed" and isinstance(p.get("item"), dict):
                self.item(p["item"], at)
            elif event == "user_message":
                self.say("user", message(p.get("message")), None, at)
            elif event == "agent_message":
                self.say("assistant", message(p.get("message")), p.get("phase"), at)
            elif event in ("turn_aborted", "task_aborted"):
                self.status = "aborted"
            elif event == "task_complete":
                self.status = "failed" if p.get("error") else "ended"
                self.say("assistant", message(p.get("last_agent_message")), "final_answer", at)


# Match just the outer Codex envelope. Unfamiliar encodings use the normal JSON parser.
# The filters must not depend on words inside user content or tool output.
ENVELOPE = re.compile(
    rb'^\{"timestamp":\s*"([^"]{10,40})",\s*(?:"ordinal":\s*\d+,\s*)?'
    rb'"type":\s*"([^"]+)",\s*"payload":\s*\{"type":\s*"([^"]+)"'
)
ITEM = re.compile(rb'"item":\s*\{"type":\s*"([^"]+)"')
OUTPUT = re.compile(rb',\s*"aggregated_output":\s*"')
# The output string can precede the exit code, follow it, or be the last field.
OUTPUT_END = re.compile(rb'"\s*(?=,\s*"[\w-]+"\s*:|\}+\s*$)')
CHUNK = 64 * 1024


def read_record(f, line, brief=False, activity=False):
    """Discard bulk tool data before decoding, including multi-megabyte JSONL lines."""
    match = ENVELOPE.match(line, 0, 256)
    ignore = False
    command = False
    if match:
        kind, event = match[2], match[3]
        if kind == b"response_item":
            ignore = event != b"message" or b'"role":"developer"' in line[:260]
        elif kind == b"event_msg" and event == b"item_completed":
            item = ITEM.search(line, match.end(), 512)
            if item:
                command = item[1] == b"CommandExecution"
                ignore = item[1] not in (b"UserMessage", b"AgentMessage", b"FileChange", b"CommandExecution")
                if brief and (command or item[1] == b"FileChange"):
                    ignore = True
        elif kind == b"event_msg":
            ignore = event in (b"token_count", b"thread_settings_applied")
        else:
            ignore = True

    # Keep only the ends of large output records. The closing quote and the next
    # field can straddle a chunk boundary, so preserve some overlap.
    output = OUTPUT.search(line) if command and not ignore else None
    tail = line
    if len(line) == CHUNK and not line.endswith(b"\n"):
        offset = f.tell() - CHUNK
        while True:
            part = f.readline(CHUNK)
            if len(part) < CHUNK or part.endswith(b"\n"):
                if tail is line and output:
                    tail = tail[output.end():]
                tail = tail[-1024:] + part
                break
            tail = part
    if not tail.endswith(b"}\n") and not tail.rstrip().endswith(b"}"):
        return {}
    if not tail.endswith(b"\n"):
        # A crash can leave a plausible-looking fragment, even ending in braces.
        # Verify a final line without its delimiter before using its timestamp.
        if tail is not line:
            f.seek(offset)
            line = f.readline()
        return parse(line)

    if ignore:
        if activity:
            return {"timestamp": match[1].decode("ascii", errors="replace")}
        return None
    if output:
        end = OUTPUT_END.search(tail, output.end() if tail is line else 0)
        if end:
            return parse(line[:output.end()] + tail[end.start():])
    if tail is not line:
        # Nonstandard or content-bearing records still need the full JSON parser.
        f.seek(offset)
        line = f.readline()
    return parse(line)


def last_activity(path, meta):
    """Find the last complete event, scanning a torn final record in fixed-size blocks."""
    with path.open("rb") as f:
        end = pos = f.seek(0, os.SEEK_END)
        width = 8192
        while pos:
            start = max(0, pos - width)
            f.seek(start)
            block = f.read(pos - start)
            stop = len(block)
            while stop:
                split = block.rfind(b"\n", 0, stop)
                if split < 0 and start:
                    break
                offset = start + split + 1
                if offset < end:
                    if end <= pos:
                        event = parse(block[split + 1:end - start])
                    else:
                        f.seek(offset)
                        event = read_record(f, f.readline(CHUNK), activity=True)
                    at = timestamp(event.get("timestamp"))
                    if at:
                        return at
                end = offset - 1
                stop = split
                if split <= 0:
                    break
            pos = start
            width = CHUNK
    return timestamp(meta.get("timestamp")) or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)


def collect(f, history, brief, valid=None):
    """Merge completed turns immediately. Only a rollback needs a second pass."""
    result = Turn(history)
    turn = None
    skipped = index = 0
    live = None
    at = None
    while line := f.readline(CHUNK):
        event = read_record(f, line, brief)
        if event is None:
            continue
        if not event:
            skipped += 1
            continue
        kind, p = event.get("type"), event["payload"]
        if kind not in ("event_msg", "response_item"):
            continue
        if kind == "event_msg" and p.get("type") == "thread_rolled_back":
            n = p.get("num_turns")
            if isinstance(n, int) and n > 0:
                if live is None:
                    live = list(range(1, index + 1))
                del live[-n:]
            continue
        if index == 0 or (live is not None and not live) or (
                kind == "event_msg" and p.get("type") == "task_started"):
            if turn:
                result.merge(turn)
            index += 1
            if live is not None:
                live.append(index)
            turn = Turn(history) if valid is None or index in valid else None
        if turn:
            stamp = timestamp(event.get("timestamp"))
            at = iso(stamp) if stamp else at
            turn.receive(kind, p, at)
    if live is not None and valid is None:
        f.seek(0)
        return collect(f, history, brief, set(live))
    if turn:
        result.merge(turn)
    return result, skipped


def read_session(path, sid, meta, note, history, when, brief):
    with path.open("rb", buffering=CHUNK) as f:
        state, skipped = collect(f, history, brief)
    if not state.users.count and not note:
        return None
    result = {
        "id": sid, "updated": iso(when), "status": state.status, "writer": writer(sid),
        "branch_at_start": clean(meta["branch"], 120), "checkpoint": note,
        "requests": [visible(entry) for entry in state.users.items],
        "messages": [visible(entry) for entry in state.progress.items],
        "patch_paths": list(deque(state.files, maxlen=35)), "checks": list(state.checks),
        "skipped_lines": skipped,
    }
    if state.users.count > history:
        result["first_request"] = visible(state.users.first)
        result["omitted_requests"] = state.users.count - history - 1
    if state.progress.count > history:
        result["omitted_messages"] = state.progress.count - history
    if len(state.files) > 35:
        result["omitted_paths"] = len(state.files) - 35
    return result


def summary(session):
    info = {k: session[k] for k in ("id", "updated", "status", "writer", "branch_at_start")}
    note = session["checkpoint"]
    if note:
        info["goal"] = clip(note["goal"], 150)
    requests = [u["text"] for u in session["requests"]]
    if requests:
        info["last_request"] = clip(requests[-1], 160)
        longest = max(requests, key=len)
        if longest != requests[-1]:
            info["context"] = clip(longest, 140)
    if session["messages"]:
        info["last_message"] = clip(session["messages"][-1]["text"], 120)
    return info


def checkpoint_only(sid, note):
    return {
        "id": sid, "updated": note["saved_at"], "status": "checkpoint_only",
        "writer": writer(sid), "checkpoint": note, "branch_at_start": None,
        "requests": [], "messages": [], "checks": [], "patch_paths": [], "skipped_lines": 0,
    }


def unique(prefix, candidates):
    if not ID.fullmatch(prefix):
        raise ValueError("请指定有效的会话 ID 或唯一前缀。")
    matches = [sid for sid in candidates if sid.startswith(prefix)]
    if len(matches) != 1:
        raise ValueError("本目录找不到唯一匹配的旧会话，请用 list 确认 ID。")
    return matches[0]


HELP = """Recover visible Codex progress in the current directory.
  session.py show [--id PREFIX | --unfinished] [--history N]  (1-50, default 6)
  session.py list [--limit N]                                 (1-100, default 8)
  session.py save [--from PREFIX]  < checkpoint.json
The save command expects goal, done, checks and next as JSON strings."""


def arguments(argv):
    modes = {"show": ["id=", "unfinished", "history="], "list": ["limit="], "save": ["from="]}
    if "-h" in argv or "--help" in argv:
        print(HELP)
        sys.exit(0)
    if not argv or argv[0] not in modes:
        raise ValueError(HELP)
    try:
        options, extra = getopt.getopt(argv[1:], "", modes[argv[0]])
    except getopt.GetoptError as exc:
        raise ValueError(str(exc)) from exc
    opts = dict(options)
    if extra or ("--id" in opts and "--unfinished" in opts):
        raise ValueError(HELP)
    return SimpleNamespace(mode=argv[0], id=opts.get("--id"), source=opts.get("--from"),
                           unfinished="--unfinished" in opts, history=int(opts.get("--history", 6)),
                           limit=int(opts.get("--limit", 8)))


def main():
    args = arguments(sys.argv[1:])
    if not 1 <= args.limit <= 100:
        raise ValueError("limit 应在 1 到 100 之间。")
    if not 1 <= args.history <= 50:
        raise ValueError("history 应在 1 到 50 之间。")

    # Saving an existing checkpoint does not require searching unrelated threads.
    if args.mode == "save" and args.source is None and THREAD and ID.fullmatch(THREAD):
        for sid, (_, meta) in headers(f"rollout-*-{THREAD}.jsonl"):
            if sid == THREAD and meta["primary"] and same_directory(meta):
                return save(note_path(meta, THREAD), None)

    # Keep only ids of non-candidates, to avoid resurrecting stale checkpoints.
    known = set()
    catalog = {}
    directories = {}
    for sid, entry in headers():
        known.add(sid)
        meta = entry[1]
        if sid == THREAD:
            catalog[sid] = entry
        elif sid not in CURRENT and meta["primary"] and isinstance(meta["cwd"], str):
            cwd = meta["cwd"]
            if cwd not in directories:
                directories[cwd] = same_directory(meta)
            if directories[cwd]:
                catalog[sid] = entry
    current = catalog.get(THREAD, (None, None))[1]
    candidates = {sid: (path, meta) for sid, (path, meta) in catalog.items()
                  if sid not in CURRENT and (not current or owner(meta) == owner(current))}

    # Only the matching local account + directory can supply standalone checkpoints.
    if current and same_directory(current):
        for path in note_dir(current).glob("*.json"):
            sid = path.stem
            if ID.fullmatch(sid) and sid not in CURRENT and sid not in known:
                candidates[sid] = (None, current)

    if args.mode == "save":
        if not current or not current["primary"] or not same_directory(current):
            raise ValueError("未识别到本目录的当前主会话，未写入断点。")
        source = unique(args.source, candidates) if args.source else None
        return save(note_path(current, THREAD), source)

    if args.mode == "show" and args.id is not None:
        sid = unique(args.id, candidates)
        candidates = {sid: candidates[sid]}

    output = {"cwd": str(CWD), "unreadable": 0}
    ranked = []
    note_dirs = {}
    for sid, (path, meta) in candidates.items():
        scope = owner(meta)
        if scope not in note_dirs:
            note_dirs[scope] = note_dir(meta)
        note = load_note(note_dirs[scope] / (sid + ".json"))
        when = timestamp(note["saved_at"]) if note else None
        if path is not None:
            try:
                latest = last_activity(path, meta)
                when = max(when, latest) if when else latest
            except OSError:
                output["unreadable"] += 1
                path = None
        if when:
            ranked.append((when, sid, path, meta, note))

    sessions = []
    ranked.sort(reverse=True)
    for when, sid, path, meta, note in ranked:
        try:
            history = args.history if args.mode == "show" else 6
            result = read_session(path, sid, meta, note, history, when, args.mode == "list") if path else None
        except OSError:
            output["unreadable"] += 1
            result = None
        if not result and note:
            result = checkpoint_only(sid, note)
        if not result:
            continue
        if args.mode == "show":
            if args.unfinished and result["status"] == "ended":
                # A later turn might already have finished the work that failed.
                later = output.setdefault("newer_ended", [])
                if len(later) < 3:
                    later.append(summary(result))
                continue
            if args.unfinished and result["writer"] == "held" and result["status"] == "incomplete":
                output.setdefault("skipped_open", []).append(sid)
                continue
            return {**output, "session": result}
        sessions.append(summary(result))
        if len(sessions) >= args.limit:
            break
    if args.mode == "list":
        return {**output, "sessions": sessions}
    return {**output, "session": None}


if __name__ == "__main__":
    try:
        output = main()
        if sys.stdout.isatty():
            print(json.dumps(output, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(output, ensure_ascii=False, separators=(",", ":")))
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)

