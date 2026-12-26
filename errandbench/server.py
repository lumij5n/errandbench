"""Local tool server: MCP over HTTP at /mcp, plain JSON at /tools/<name>."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from .tools import TOOLS, json_schema


class ToolServer:
    """Serves whichever scenario is currently running. Listens on localhost only."""

    def __init__(self, port: int = 8765):
        self.call = None
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def reply(self, code, body=None):
                data = b"" if body is None else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/tools":
                    return self.reply(200, {n: {"description": t["description"], "input": json_schema(n)}
                                            for n, t in TOOLS.items()})
                self.reply(405)

            def do_DELETE(self):
                self.reply(405)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                # A web page in a browser must not be able to drive the tools.
                if self.headers.get("Origin"):
                    return self.reply(403, {"error": "Browser requests are not allowed."})
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:
                    return self.reply(400, {"error": "Invalid JSON."})
                if self.path.startswith("/tools/"):
                    return self.reply(200, outer.use(self.path[7:], body))
                if self.path.rstrip("/") != "/mcp" or not isinstance(body, dict):
                    return self.reply(404, {"error": "Not found."})
                if "id" not in body:
                    return self.reply(202)
                self.reply(200, outer.rpc(body))

        self.http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def use(self, name: str, args: dict) -> dict:
        with self.lock:
            if self.call is None:
                return {"error": "No scenario is running."}
            return self.call(name, args if isinstance(args, dict) else {})

    def rpc(self, m: dict) -> dict:
        method, params = m.get("method"), m.get("params") or {}
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                      "serverInfo": {"name": "errands", "version": __version__}}
        elif method == "tools/list":
            result = {"tools": [{"name": n, "description": t["description"], "inputSchema": json_schema(n)}
                                for n, t in TOOLS.items()]}
        elif method == "tools/call":
            out = self.use(params.get("name", ""), params.get("arguments") or {})
            result = {"content": [{"type": "text", "text": json.dumps(out)}], "isError": "error" in out}
        elif method == "ping":
            result = {}
        else:
            return {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "Method not found"}}
        return {"jsonrpc": "2.0", "id": m["id"], "result": result}

    def close(self):
        self.http.shutdown()
        self.http.server_close()
