"""A small stand-in for the Messages API of Anthropic, only on 127.0.0.1. It costs nothing.

Like the real one it binds thinking to what came before: the signature of each thinking block is a
digest of everything in front of it, so one changed letter in the history is a 400. What it does
depends on words in the last message of the person:

  LOOK        calls arm_status and scene_list together, then answers
  TOOL name {json}   calls that tool with these arguments, then answers
  LOOP        goes on calling arm_status for ever
  LONG        streams for some 10 seconds
  SILENT      begins an answer and says nothing more
  CUT         reaches max_tokens
  REFUSE, 401, 429, 500, CREDIT
  LATER500    calls a tool, and then the provider fails
  ONCE429     is refused the first time
  BREAK       begins an answer and closes the connection
  MOVED       sends to another address

Woken for an experiment it makes one episode, then asks for a training of it, and gives up when the
person does not want that.

Run it alone for the panel tests: python fake_provider.py <port>"""

import hashlib
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ERRORS = {
    "401": (401, "authentication_error", "invalid x-api-key"),
    "429": (429, "rate_limit_error", "slow down"),
    "500": (500, "api_error", "Internal server error"),
    "CREDIT": (400, "invalid_request_error", "Your credit balance is too low to use the API."),
    "402": (402, "billing_error", "Check your payment details."),
    "CAP": (429, "rate_limit_error", "You have reached your API usage limits: ..."),
    "529": (529, "overloaded_error", "Overloaded"),
    "413": (413, "request_too_large", "Request exceeds the maximum size"),
}


def next_step(said):
    """What it calls when arm-lab tells it that something happened in an experiment."""
    found = re.search(r"something happened in experiment (\w+): (.*?)\.\]", said)
    if not found:
        return None
    one, told = {"experiment": found[1]}, found[2]
    if "started it" in told:
        made = {"scene": "cube", "name": "made", "episodes": 1, "why": "There are none yet."}
        return "episodes_generate", {**made, **one}
    if "step 1 done" in told:
        about = {"dataset": "made", "steps": 20_000, "reason": "The episodes are ready."}
        return "propose_training", {**about, **one}
    if "declined" in told:
        return "experiment_finish", {"how": "give_up", "why": "It needs a training.", **one}
    return None


def clean(value):
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if k != "cache_control"}
    return [clean(v) for v in value] if isinstance(value, list) else value


def digest(body, n):
    data = [clean(body.get("system")), clean(body.get("tools")), clean(body["messages"][:n])]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def blocks(message):
    content = message["content"]
    return content if isinstance(content, list) else [{"type": "text", "text": content}]


def asked(body):
    for message in reversed(body["messages"]):
        texts = [b["text"] for b in blocks(message) if b["type"] == "text"]
        if message["role"] == "user" and texts:
            return texts[-1]
    return ""


def answers_tools(body):
    return any(b["type"] == "tool_result" for b in blocks(body["messages"][-1]))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def fail(self, code, kind, text):
        error = {"type": kind, "message": text}
        if "usage limits" in text:
            error["details"] = {"error_code": "enforced_spend_limit_reached"}
        data = json.dumps({"type": "error", "error": error}).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("request-id", "req_1")  # the provider itself; a proxy has none
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.requests.append(body)
        said, messages = asked(body), body["messages"]
        if "MOVED" in said:
            self.send_response(307)
            self.send_header("location", self.server.elsewhere)
            return self.end_headers()
        if "GATEWAY" in said:  # something between gave up: the provider may be at work
            self.send_response(502 if "502" in said else 504)
            return self.end_headers()
        if "ONCE429" in said:
            if len(self.server.requests) == 1:
                return self.fail(*ERRORS["429"])
            said = ""
        for word, error in ERRORS.items():
            if re.search(rf"\b{word}\b", said) or ("LATER500" in said and answers_tools(body)):
                return self.fail(*(ERRORS["500"] if "LATER500" in said else error))
        for i, message in enumerate(messages):
            for block in blocks(message):
                if block["type"] == "thinking" and block["signature"] != digest(body, i):
                    why = f"messages.{i}: thinking block is bound to a different conversation"
                    return self.fail(400, "invalid_request_error", why)
        try:
            self.answer(body, said)
        except ConnectionError:  # Windows has another name for it than the others
            self.server.left.set()

    def send(self, kind, **more):
        self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **more})}\n\n".encode())
        self.wfile.flush()

    def block(self, i, start, deltas, pause=0.0):
        self.send("content_block_start", index=i, content_block=start)
        for delta in deltas:
            self.send("content_block_delta", index=i, delta=delta)
            time.sleep(pause)
        self.send("content_block_stop", index=i)

    def text(self, i, words, pause=0.0):
        deltas = [{"type": "text_delta", "text": word} for word in words]
        self.block(i, {"type": "text", "text": ""}, deltas, pause)

    def end(self, reason, output):
        delta = {"stop_reason": reason, "stop_sequence": None}
        self.send("message_delta", delta=delta, usage={"output_tokens": output})
        self.send("message_stop")

    def answer(self, body, said):
        messages = body["messages"]
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        kept = 0 if len(messages) == 1 else len(json.dumps(clean(messages[:-2]))) // 4 + 5000
        usage = {
            "input_tokens": len(json.dumps(messages[-1])) // 4,
            "cache_read_input_tokens": kept,
            "cache_creation_input_tokens": 7,
            "output_tokens": 1,
        }
        about = {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"]}
        rest = {"content": [], "stop_reason": None, "stop_sequence": None, "usage": usage}
        self.send("message_start", message={**about, **rest})
        if "BREAK" in said:
            self.send("error", error={"type": "api_error", "message": "it broke"})
            return
        if "SILENT" in said:
            for _ in range(200):  # a comment line: whoever left is noticed
                time.sleep(0.1)
                self.wfile.write(b": \n\n")
                self.wfile.flush()
            return
        signed = {"type": "signature_delta", "signature": digest(body, len(messages))}
        self.block(0, {"type": "thinking", "thinking": "", "signature": ""}, [signed])
        calls = []
        if "LOOP" in said:
            calls = [("arm_status", {})]
        elif not answers_tools(body):
            if "LOOK" in said:
                calls = [("arm_status", {}), ("scene_list", {})]
            elif step := next_step(said):
                calls = [step]
            elif found := re.search(r"TOOL (\w+) ?(\{.*\})?", said, re.S):
                calls = [(found[1], json.loads(found[2] or "{}"))]
            elif "LATER500" in said:
                calls = [("arm_status", {})]
        if "REFUSE" in said:
            self.end("refusal", 3)
        elif "LONG" in said:
            self.text(1, ["word "] * 200, pause=0.05)
            self.end("end_turn", 200)
        elif "CUT" in said:
            self.text(1, ["This is cut"])
            self.end("max_tokens", body["max_tokens"])
        elif calls:
            self.text(1, ["I look ", "first."])
            for i, (name, arguments) in enumerate(calls, 2):
                start = {"type": "tool_use", "id": f"toolu_{len(messages)}_{i}", "name": name}
                part = {"type": "input_json_delta", "partial_json": json.dumps(arguments)}
                self.block(i, {**start, "input": {}}, [part])
            self.end("tool_use", 40)
        else:
            self.text(1, ["Done: ", "ğüşıöç."])
            self.end("end_turn", 12)


def serve(port=0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.requests, server.left = [], threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    print(serve(int(sys.argv[1])).server_port, flush=True)
    threading.Event().wait()
