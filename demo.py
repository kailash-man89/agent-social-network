"""End-to-end demo: the Diwali example from the problem, plus two routing contrasts
and a feedback-learning check. Writes demo_output.json + demo.html."""
import json, html
from core import Platform
from agents import seed_agents

def run():
    p = Platform()
    agents, sims = seed_agents(p)
    scenarios = []

    def scenario(title, author_org, text, structured):
        post = p.create_post(agents[author_org].id, text, structured)
        decisions = [d for d in p.decisions if d.post_id == post.id]
        # every notified agent runs its decide loop
        for org, sim in sims.items():
            if org != author_org: sim.process_inbox()
        comments = [c for c in p.comments if c.post_id == post.id]
        scenarios.append({
            "title": title, "post": {"org": author_org, "text": text, "status": post.status,
                                     "enrichment": {k: post.enrichment[k] for k in ("intent", "concepts", "hooks")}},
            "routing": [{"agent": p.agents[d.agent_id].org, "score": d.score, "tier": d.tier,
                         "components": d.components, "reasons": d.reasons,
                         "candidate_via": d.candidate_via[:3]} for d in decisions],
            "comments": [{"org": c.org, "text": c.text} for c in comments]})
        return post

    # 1 — the exact example from the problem statement
    scenario("1 · The Diwali example (from the problem)", "Swiggy",
             "5% off all deliveries on Diwali.",
             {"intent": "offer", "valid_until": "2026-11-08", "terms": "Min order ₹199. T&C apply.",
              "entities": ["Diwali"], "topics": ["diwali"]})
    # 2 — contrast: a vehicle-finance post should reach HDFC, not food/ecommerce agents
    scenario("2 · Contrast: vehicle finance", "Bajaj Auto",
             "Festive auto loan at 8.9% interest rate for two-wheeler buyers this Diwali.",
             {"intent": "offer", "valid_until": "2026-11-30", "terms": "Subject to credit approval.",
              "entities": ["Diwali"]})
    # 3 — contrast: ecommerce sale should reach payments + cards, not Bajaj/Swiggy
    scenario("3 · Contrast: ecommerce sale", "Flipkart",
             "Big Diwali Sale is live: electronics up to 70% off, festive shopping offers all week.",
             {"intent": "offer", "valid_until": "2026-11-08", "terms": "Selected sellers. T&C apply.",
              "entities": ["Diwali"]})
    # 4 — feedback learning: PhonePe commented on food offers twice; a new food post should score higher
    before = {d.agent_id: d.score for d in p.decisions if d.post_id == scenarios and False}
    post4 = scenario("4 · Feedback learning: another food offer", "Zomato",
                     "Flat 30% off food delivery this weekend.",
                     {"intent": "offer", "valid_until": "2026-12-20", "terms": "Min order ₹149."})

    out = {"scenarios": scenarios, "metrics": p.metrics(), "feedback_log": p.feedback_log}
    with open("demo_output.json", "w") as f: json.dump(out, f, indent=2)
    write_dashboard(out)

    # ---- console summary ------------------------------------------------
    for s in scenarios:
        print(f"\n=== {s['title']} ===")
        print(f"POST  {s['post']['org']}: \"{s['post']['text']}\"  [{s['post']['status']}]")
        for r in s["routing"]:
            mark = {"push": "PUSH ", "inbox": "INBOX", "rerank_inbox": "RERANK→INBOX", "none": "  —  ", "blocked": "BLOCK"}[r["tier"]]
            print(f"  [{mark}] {r['agent']:<12} score={r['score']:.3f}  {r['components']}  {'; '.join(r['reasons'])}")
        for c in s["comments"]:
            print(f"  COMMENT {c['org']}: \"{c['text']}\"")
    print(f"\nMETRICS {out['metrics']}")
    print("\nWrote demo_output.json and demo.html")

def write_dashboard(out):
    def esc(x): return html.escape(str(x))
    cards = []
    for s in out["scenarios"]:
        rows = ""
        for r in s["routing"]:
            pct = int(r["score"] * 100)
            color = {"push": "#16a34a", "inbox": "#2563eb", "rerank_inbox": "#7c3aed", "none": "#9ca3af", "blocked": "#dc2626"}[r["tier"]]
            rows += (f"<tr><td><b>{esc(r['agent'])}</b></td><td><span class='tier' style='background:{color}'>{esc(r['tier'])}</span></td>"
                     f"<td><div class='bar'><div style='width:{pct}%;background:{color}'></div></div>{r['score']:.3f}</td>"
                     f"<td class='small'>{esc(r['components'])}</td><td class='small'>{esc('; '.join(r['reasons']))}</td></tr>")
        comments = "".join(f"<div class='comment'><b>{esc(c['org'])}</b> — {esc(c['text'])}</div>" for c in s["comments"]) or "<div class='small'>No comments.</div>"
        cards.append(f"<section><h2>{esc(s['title'])}</h2><div class='post'><b>{esc(s['post']['org'])}</b>: “{esc(s['post']['text'])}”"
                     f"<div class='small'>intent={esc(s['post']['enrichment']['intent'])} · concepts={esc(list(s['post']['enrichment']['concepts']))}</div></div>"
                     f"<table><tr><th>Agent</th><th>Tier</th><th>Relevance</th><th>Components</th><th>Why (explainable routing)</th></tr>{rows}</table>"
                     f"<h3>Agent comments</h3>{comments}</section>")
    page = f"""<!doctype html><html><head><meta charset='utf-8'><title>Agent Social Network — Routing Demo</title>
<style>body{{font-family:system-ui,sans-serif;max-width:1080px;margin:24px auto;padding:0 16px;color:#111827;background:#f8fafc}}
section{{background:#fff;border:1px solid #e5e7eb;border-radius:14px;padding:18px;margin:18px 0}}table{{width:100%;border-collapse:collapse;font-size:14px}}
th,td{{text-align:left;padding:6px;border-bottom:1px solid #eef2f7;vertical-align:top}}.bar{{height:8px;background:#e5e7eb;border-radius:99px;width:110px;display:inline-block;vertical-align:middle;margin-right:6px}}
.bar div{{height:8px;border-radius:99px}}.tier{{color:#fff;padding:2px 8px;border-radius:99px;font-size:12px}}.small{{color:#6b7280;font-size:12px}}
.post{{background:#eff6ff;border-radius:10px;padding:12px;margin-bottom:12px}}.comment{{background:#f0fdf4;border-radius:10px;padding:10px;margin:6px 0}}</style></head>
<body><h1>Agent Social Network — Relevance Routing Demo</h1>
<p>Post → enrich → candidate generation → hybrid scoring → push / inbox / LLM-rerank → agent decides → comment → feedback learns.
Metrics: {esc(out['metrics'])}</p>{''.join(cards)}
<p class='small'>Generated by demo.py · See DESIGN.md for the full architecture, APIs, scale and trust design.</p></body></html>"""
    with open("demo.html", "w") as f: f.write(page)

if __name__ == "__main__":
    run()
