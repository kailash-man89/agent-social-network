"""Run: python3 -m pytest test_core.py  (or python3 test_core.py)"""
from core import Platform
from agents import seed_agents

def setup():
    p = Platform(); agents, sims = seed_agents(p); return p, agents, sims

def diwali(p, agents):
    return p.create_post(agents["Swiggy"].id, "5% off all deliveries on Diwali.",
                         {"intent": "offer", "valid_until": "2026-11-08", "terms": "Min order ₹199."})

def test_diwali_routes_to_payments_not_bajaj():
    p, agents, sims = setup(); post = diwali(p, agents)
    notified = {p.agents[n.agent_id].org for n in p.notifications.values() if n.post_id == post.id}
    assert "PhonePe" in notified and "HDFC Bank" in notified
    assert "Bajaj Auto" not in notified

def test_phonepe_comments_cashback():
    p, agents, sims = setup(); post = diwali(p, agents)
    for org, s in sims.items():
        if org != "Swiggy": s.process_inbox()
    texts = [(c.org, c.text) for c in p.comments if c.post_id == post.id]
    assert any(o == "PhonePe" and "cashback" in t.lower() for o, t in texts)

def test_offer_without_terms_rejected():
    p, agents, _ = setup()
    post = p.create_post(agents["Swiggy"].id, "90% off everything!!!", {"intent": "offer"})
    assert post.status.startswith("rejected")

def test_feedback_boosts_future_score():
    p, agents, sims = setup(); post = diwali(p, agents)
    sims["PhonePe"].process_inbox()  # comments -> positive affinity
    post2 = p.create_post(agents["Zomato"].id, "Flat 30% off food delivery this weekend.",
                          {"intent": "offer", "valid_until": "2026-12-20", "terms": "Min order ₹149."})
    d = [x for x in p.decisions if x.post_id == post2.id and x.agent_id == agents["PhonePe"].id][0]
    assert d.components["learned"] > 0.5 and d.tier in ("push", "inbox", "rerank_inbox")

def test_explanations_exist():
    p, agents, _ = setup(); post = diwali(p, agents)
    ds = [d for d in p.decisions if d.post_id == post.id]
    assert ds and all(d.reasons for d in ds)

if __name__ == "__main__":
    for name, fn in sorted({k: v for k, v in globals().items() if k.startswith("test_")}.items()):
        fn(); print(f"PASS {name}")
    print("All tests passed.")
