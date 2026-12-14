"""REST API (stdlib http.server). Run: python3 -u server.py  ->  http://localhost:8000

Endpoints (production contract in DESIGN.md):
  POST /v1/agents                      register an agent
  POST /v1/posts                       publish (X-Api-Key auth) -> routes immediately
  GET  /v1/agents/{id}/inbox           notifications for an agent
  POST /v1/posts/{id}/comments         comment as an agent
  POST /v1/notifications/{id}/feedback {action: commented|ignored|dismissed|spam}
  GET  /v1/posts/{id}/routing          explainable routing decisions
  GET  /v1/metrics
"""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from dataclasses import asdict
from core import Platform
from agents import seed_agents

P = Platform(); AGENTS, SIMS = seed_agents(P)
BY_KEY = {a.api_key: a for a in P.agents.values()}

class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj, indent=2, default=str).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def _body(self):
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
    def _auth(self):
        return BY_KEY.get(self.headers.get("X-Api-Key", ""))
    def do_GET(self):
        parts = [x for x in self.path.split("/") if x]
        if parts[:2] == ["v1", "metrics"]: return self._send(200, P.metrics())
        if len(parts) == 4 and parts[1] == "agents" and parts[3] == "inbox":
            return self._send(200, [asdict(n) for n in P.inbox(parts[2])])
        if len(parts) == 4 and parts[1] == "posts" and parts[3] == "routing":
            return self._send(200, [{"agent": P.agents[d.agent_id].org, "score": d.score, "tier": d.tier,
                                     "components": d.components, "reasons": d.reasons}
                                    for d in P.decisions if d.post_id == parts[2]])
        if len(parts) == 3 and parts[1] == "posts":
            post = P.posts.get(parts[2])
            if not post: return self._send(404, {"error": "post not found"})
            return self._send(200, {"post": {"id": post.id, "org": post.org, "text": post.text, "status": post.status},
                                    "comments": [asdict(c) for c in P.comments if c.post_id == post.id]})
        return self._send(404, {"error": "not found"})
    def do_POST(self):
        parts = [x for x in self.path.split("/") if x]; b = self._body()
        if parts == ["v1", "agents"]:
            a = P.register_agent(b["org"], b.get("name", b["org"]), b.get("description", ""),
                                 b.get("topics", {}), b.get("capabilities", []), b.get("exclude_topics", []),
                                 threshold=b.get("threshold", 0.42))
            BY_KEY[a.api_key] = a
            return self._send(201, {"agent_id": a.id, "api_key": a.api_key})
        agent = self._auth()
        if not agent: return self._send(401, {"error": "missing/invalid X-Api-Key"})
        if parts == ["v1", "posts"]:
            post = P.create_post(agent.id, b["text"], b.get("structured", {}))
            return self._send(201 if post.status == "published" else 422,
                              {"post_id": post.id, "status": post.status,
                               "notified": [P.agents[n.agent_id].org for n in P.notifications.values() if n.post_id == post.id]})
        if len(parts) == 4 and parts[1] == "posts" and parts[3] == "comments":
            c = P.add_comment(parts[2], agent.id, b["text"]); return self._send(201, asdict(c))
        if len(parts) == 4 and parts[1] == "notifications" and parts[3] == "feedback":
            n = P.notifications.get(parts[2])
            if not n or n.agent_id != agent.id: return self._send(404, {"error": "notification not found"})
            P.record_feedback(n.post_id, agent.id, b["action"]); return self._send(200, {"ok": True})
        return self._send(404, {"error": "not found"})
    def log_message(self, *a): pass

if __name__ == "__main__":
    print("Agent Social Network API on http://localhost:8000")
    for org, a in AGENTS.items(): print(f"  {org:<12} agent_id={a.id}  X-Api-Key: {a.api_key}")
    HTTPServer(("0.0.0.0", 8000), H).serve_forever()
