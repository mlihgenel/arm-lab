"""Stands in for ``python -m arm_lab_assistant``: the same lines, without a model and without a
dependency. What it does depends on the text of the person. ``FAKE_LOG`` gets what it was given."""

import json
import os
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.request

out = threading.Lock()
allowed = queue.Queue()
cancelled = threading.Event()


def emit(**message):
    with out:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()


def note(**message):
    with open(os.path.join(os.path.dirname(sys.argv[1]), "seen.jsonl"), "a") as file:
        file.write(json.dumps(message) + "\n")


def call(start, turn, name, arguments, seq):
    body = {"name": name, "arguments": arguments, "turn": turn, "seq": seq}
    headers = {"authorization": f"Bearer {start['agent_key']}", "content-type": "application/json"}
    url = start["agent_url"] + "/api/assistant/call"
    request = urllib.request.Request(url, json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:
            return json.loads(reply.read())
    except urllib.error.HTTPError as exc:
        return {"status": exc.code, **json.loads(exc.read())}


def message(role, text):
    return {"role": role, "content": [{"text": text}]}


def woken(start, asked):
    """One line of ``todo.jsonl`` for each wake: what it costs, the tools it calls, how it ends."""
    text, me = asked["text"], {"id": asked["id"]}
    note(woken=text)
    folder = os.path.dirname(sys.argv[1])
    with open(os.path.join(folder, "todo.jsonl")) as file:
        todo = [json.loads(line) for line in file]
    with open(os.path.join(folder, "seen.jsonl")) as file:
        before = sum('"woken"' in line for line in file)
    mine = todo[before - 1] if before <= len(todo) else {}
    if mine.get("how") == "die":
        os._exit(3)
    emit(type="reserve", n=1, usd=mine.get("usd", 0.1), **me)
    answer = allowed.get(timeout=20)
    note(allowed=answer)
    if not answer["ok"]:
        return emit(type="end", how="limit", error=answer["why"], messages=[], **me)
    name = re.search(r"experiment ([0-9a-f]{12})", text).group(1)
    for seq, (tool, arguments) in enumerate(mine.get("calls", []), 1):
        note(reply=call(start, asked["id"], tool, {**arguments, "experiment": name}, seq))
    if mine.get("how") == "wait":
        cancelled.wait(20)
        return emit(type="end", how="cancelled", messages=[], **me)
    emit(type="usage", n=1, input=1000, cache_read=0, cache_write=0, output=1000, **me)
    new = [message("user", text), message("assistant", "Done.")]
    return emit(type="end", how=mine.get("how", "done"), messages=new, **me)


def turn(start, asked):
    if asked["text"].startswith("[arm-lab: something happened in experiment "):
        return woken(start, asked)
    text, me = asked["text"], {"id": asked["id"]}
    words = text.split("\n")[-1].split(" ", 2)
    new = [message("user", text)]
    emit(type="reserve", n=1, usd=float(words[1]) if words[0] == "PAY" else 0.25, **me)
    answer = allowed.get(timeout=20)
    note(allowed=answer)
    if not answer["ok"]:
        return emit(type="end", how="limit", error=answer["why"], messages=[], **me)
    if words[0] == "LIE":
        lies = {
            "again": {"type": "reserve", "n": 1, "usd": 0},
            "huge": {"type": "usage", "n": 1, "input": 10**400, "cache_read": 0}
            | {"cache_write": 0, "output": 0},
            "unasked": {"type": "usage", "n": 7, "input": 0, "cache_read": 0}
            | {"cache_write": 0, "output": 0},
            "secret": {"type": "usage", "n": start["agent_key"], "input": 0, "cache_read": 0}
            | {"cache_write": 0, "output": 0},
        }
        emit(**me, **lies[words[1]])
        time.sleep(30)
    if words[0] == "HALF":
        half = {"role": "assistant", "content": [{"text": "\ud800"}]}
        return emit(type="end", how="done", messages=[*new, half], **me)
    if words[0] == "ECHO":
        why = f"{start['key']} and {start['agent_key']} are wrong"
        return emit(type="end", how="provider", error=why, messages=[], **me)
    if words[0] == "DIE":
        os._exit(3)
    if words[0] == "NOISE":
        emit(type="text", seq="x", delta=4, **me)
        time.sleep(30)
    if words[0] == "KEY":
        emit(type="usage", n=1, input=0, cache_read=0, cache_write=0, output=0, **me)
        return emit(type="end", how="key", messages=[], **me)
    seq = 1
    if words[0] == "CALL":
        emit(type="text", seq=1, delta="I look. ", **me)
        reply = call(start, asked["id"], words[1], json.loads(words[2]), 2)
        note(reply=reply)
        if cancelled.is_set():
            return emit(type="end", how="cancelled", messages=new, **me)
        seq = 3
    if words[0] == "THEN":  # calls a tool and goes on talking
        call(start, asked["id"], words[1], json.loads(words[2]), 1)
        cancelled.wait(20)
        return emit(type="end", how="cancelled", messages=new, **me)
    if words[0] in ("WAIT", "DEAF"):
        emit(type="text", seq=1, delta="Working", **me)
        cancelled.wait(20 if words[0] == "WAIT" else 0) or time.sleep(20)
        return emit(type="end", how="cancelled", messages=new, **me)
    for part in ("Hello ", "ğ."):
        emit(type="text", seq=seq, delta=part, **me)
        seq += 1
    emit(type="usage", n=1, input=1000, cache_read=100000, cache_write=1000, output=1000, **me)
    emit(type="end", how="done", messages=[*new, message("assistant", "Hello ğ.")], **me)


start = json.loads(sys.stdin.readline())
note(start=start, env=sorted(os.environ), pid=os.getpid())
emit(type="ready")
for line in sys.stdin:
    got = json.loads(line)
    note(got=got)
    if got["type"] == "turn":
        cancelled.clear()
        allowed.queue.clear()
        threading.Thread(target=turn, args=(start, got), daemon=True).start()
    elif got["type"] == "allow":
        allowed.put(got)
    elif got["type"] == "cancel":
        cancelled.set()
