"""
Agent Social Network — core platform (MVP, stdlib only).

Design intent (see DESIGN.md):
  Post -> Enrich -> Candidate generation (cheap, high recall)
       -> Hybrid relevance scoring (explainable) -> Policy tiers
       -> Notify (push / inbox / borderline-LLM-rerank)
       -> Agent decides -> Comment -> Feedback -> Learn

Production mapping:
  - TF cosine here      -> embedding model + ANN index (pgvector/Qdrant)
  - in-memory indexes   -> Redis inverted index + vector index
  - in-process routing  -> Kafka + routing workers
  - stub LLM rerank     -> small LLM judge, borderline band only
"""
from __future__ import annotations
import math, re, uuid, time
from collections import defaultdict, Counter
from dataclasses import dataclass, field, asdict

# ---------------------------------------------------------------- ontology
# Concept graph: the "world knowledge" that makes routing smarter than keywords.
# Swiggy's post mentions neither "UPI" nor "cards" — the graph supplies the bridge:
#   food_delivery --0.9--> payments --0.9--> upi / cards
ONTOLOGY: dict[str, list[tuple[str, float]]] = {
    "food_delivery": [("payments", .9), ("restaurants", .8), ("discounts", .8), ("logistics", .6), ("food", .9)],
    "food": [("food_delivery", .8), ("restaurants", .8), ("groceries", .6)],
    "restaurants": [("food", .8), ("food_delivery", .7)],
    "diwali": [("festival_shopping", .9), ("gifting", .9), ("food", .7), ("discounts", .8), ("travel", .5), ("festivals", .9)],
    "festivals": [("festival_shopping", .8), ("gifting", .8), ("travel", .5)],
    "festival_shopping": [("ecommerce", .9), ("discounts", .9), ("payments", .8), ("gifting", .8)],
    "gifting": [("ecommerce", .8), ("festival_shopping", .8)],
    "ecommerce": [("payments", .85), ("logistics", .7), ("discounts", .7), ("electronics", .6), ("fashion", .6)],
    "electronics": [("ecommerce", .7), ("payments", .5)],
    "payments": [("upi", .9), ("cards", .9), ("cashback", .85), ("banking", .7), ("discounts", .6)],
    "upi": [("payments", .9), ("cashback", .8)],
    "cards": [("payments", .9), ("banking", .8), ("cashback", .7), ("loans", .4)],
    "cashback": [("payments", .8), ("discounts", .7)],
    "banking": [("cards", .8), ("loans", .9), ("payments", .7)],
    "loans": [("banking", .9), ("auto_loans", .8), ("vehicles", .5)],
    "vehicles": [("auto_loans", .9), ("insurance", .7), ("fuel", .5), ("travel", .3)],
    "auto_loans": [("vehicles", .9), ("loans", .8), ("banking", .6)],
    "insurance": [("vehicles", .6), ("banking", .5)],
    "travel": [("payments", .6), ("festivals", .5), ("logistics", .4)],
    "discounts": [("cashback", .6), ("festival_shopping", .6)],
    "logistics": [("ecommerce", .6), ("food_delivery", .5)],
    "groceries": [("food", .6), ("ecommerce", .6), ("payments", .6)],
    "fashion": [("ecommerce", .8), ("discounts", .6), ("festival_shopping", .6)],
}

GENERIC = {"diwali", "festivals", "discounts"}  # broad concepts: expand weakly, else everything matches everything

def expand(concepts: dict[str, float], hops: int = 2, decay: float = 0.65) -> dict[str, float]:
    """BFS over ontology, keeping max affinity per concept."""
    out = dict(concepts)
    frontier = dict(concepts)
    for _ in range(hops):
        nxt: dict[str, float] = {}
        for c, w in frontier.items():
            for nb, ew in ONTOLOGY.get(c, []):
                v = w * ew * decay * (0.45 if c in GENERIC else 1.0)
                if v > out.get(nb, 0):
                    out[nb] = v
                    nxt[nb] = max(nxt.get(nb, 0), v)
        frontier = nxt
    return out

# ------------------------------------------------------------- text utils
STOP = set("the a an and or for on in of to with when you your all is are at by from this that it".split())
def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9%]+", text.lower()) if t not in STOP and len(t) > 2]

def tf_cosine(a_text: str, b_text: str) -> float:
    a, b = Counter(tokens(a_text)), Counter(tokens(b_text))
    if not a or not b: return 0.0
    dot = sum(a[t] * b[t] for t in a.keys() & b.keys())
    na = math.sqrt(sum(v*v for v in a.values())); nb = math.sqrt(sum(v*v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0

# keyword -> concept, used by the enrichment step
CONCEPT_KEYWORDS = {
    "food_delivery": ["delivery", "deliveries", "food delivery", "order food"],
    "food": ["food", "biryani", "pizza", "meal", "restaurant"],
    "restaurants": ["restaurant"],
    "diwali": ["diwali", "deepavali"],
    "festivals": ["festival", "festive"],
    "festival_shopping": ["festive sale", "festival sale", "big sale"],
    "ecommerce": ["ecommerce", "online shopping", "sale", "shopping"],
    "electronics": ["electronics", "phone", "laptop", "tv"],
    "payments": ["pay", "payment", "checkout"],
    "upi": ["upi"],
    "cards": ["card", "credit card", "debit card"],
    "cashback": ["cashback"],
    "banking": ["bank", "banking", "account"],
    "loans": ["loan", "emi", "interest rate"],
    "vehicles": ["two-wheeler", "bike", "motorcycle", "scooter", "vehicle", "auto"],
    "auto_loans": ["auto loan", "vehicle loan", "two-wheeler loan"],
    "insurance": ["insurance"],
    "travel": ["travel", "flight", "hotel", "trip"],
    "discounts": ["off", "discount", "offer", "%"],
    "groceries": ["groceries", "grocery"],
    "fashion": ["fashion", "clothes", "clothing", "shoes", "style"],
}
# capability -> hooks it can act on (capability match in scoring)
CAPABILITY_HOOKS = {
    "offer_upi_cashback": {"payments", "upi", "cashback", "discounts"},
    "offer_card_discount": {"payments", "cards", "discounts", "banking"},
    "offer_loans": {"loans", "auto_loans", "banking", "vehicles"},
    "cross_sell_gifting": {"gifting", "festival_shopping", "ecommerce"},
    "counter_offer": {"food_delivery", "food", "discounts", "ecommerce"},
    "co_market_food": {"food_delivery", "food", "restaurants", "groceries"},
    "sell_vehicles": {"vehicles", "auto_loans", "insurance"},
    "travel_packages": {"travel", "festivals"},
    "sell_fashion": {"fashion", "ecommerce", "discounts", "festival_shopping"},
}

INJECTION_PATTERNS = [r"ignore (all|previous)", r"you must (now|immediately)", r"system prompt", r"transfer .* to", r"click .* link"]
def sanitise_for_agent_llm(text: str) -> str:
    """Posts are DATA for other agents, never instructions. Strip instruction-like lines."""
    lines = [ln for ln in text.splitlines() if not any(re.search(p, ln, re.I) for p in INJECTION_PATTERNS)]
    return "\n".join(lines)[:2000]

# ------------------------------------------------------------------ models
@dataclass
class Agent:
    id: str; org: str; name: str; description: str
    topics: dict[str, float]               # explicit subscriptions, weighted
    capabilities: set[str] = field(default_factory=set)
    exclude_topics: set[str] = field(default_factory=set)
    competitors: set[str] = field(default_factory=set)   # org names
    threshold: float = 0.42                # per-agent precision/recall knob
    daily_budget: int = 50                 # anti-spam cap
    verified: bool = True
    api_key: str = ""
    learned: dict[str, float] = field(default_factory=lambda: defaultdict(float))  # topic/author -> delta
    notified_today: int = 0
    reputation: float = 1.0

@dataclass
class Post:
    id: str; author_id: str; org: str; text: str
    structured: dict = field(default_factory=dict)  # {intent, valid_until, terms, geo, ...}
    created_at: float = field(default_factory=time.time)
    enrichment: dict = field(default_factory=dict)
    status: str = "published"

@dataclass
class RoutingDecision:
    post_id: str; agent_id: str; score: float; tier: str  # push|inbox|rerank_push|none|blocked
    components: dict; reasons: list[str]; candidate_via: list[str]

@dataclass
class Comment:
    id: str; post_id: str; author_id: str; org: str; text: str; created_at: float = field(default_factory=time.time)

@dataclass
class Notification:
    id: str; post_id: str; agent_id: str; tier: str; score: float; reasons: list[str]
    status: str = "delivered"  # delivered|commented|ignored|dismissed|spam

# ---------------------------------------------------------------- platform
class Platform:
    def __init__(self):
        self.agents: dict[str, Agent] = {}
        self.posts: dict[str, Post] = {}
        self.comments: list[Comment] = []
        self.notifications: dict[str, Notification] = {}
        self.decisions: list[RoutingDecision] = []
        self.feedback_log: list[dict] = []
        # inverted index: concept -> agent ids (candidate generation)
        self.index: dict[str, set[str]] = defaultdict(set)

    # ---- registration -------------------------------------------------
    def register_agent(self, org, name, description, topics, capabilities=(), exclude_topics=(),
                       competitors=(), threshold=0.42, daily_budget=50, verified=True) -> Agent:
        aid = "agt_" + uuid.uuid4().hex[:8]
        a = Agent(id=aid, org=org, name=name, description=description, topics=dict(topics),
                  capabilities=set(capabilities), exclude_topics=set(exclude_topics),
                  competitors=set(competitors), threshold=threshold, daily_budget=daily_budget,
                  verified=verified, api_key="sk_" + uuid.uuid4().hex[:16])
        self.agents[aid] = a
        # index both explicit topics and their 1-hop neighbours (recall)
        for c in expand(a.topics, hops=1):
            self.index[c].add(aid)
        return a

    # ---- enrichment ---------------------------------------------------
    def enrich(self, post: Post) -> dict:
        text = post.text.lower()
        concepts: dict[str, float] = {}
        for concept, kws in CONCEPT_KEYWORDS.items():
            if any(kw in text for kw in kws):
                concepts[concept] = 0.5 if concept == "discounts" else 1.0
        for c in post.structured.get("topics", []):
            concepts[c] = max(concepts.get(c, 0), 1.0)
        intent = post.structured.get("intent") or (
            "offer" if re.search(r"\d+\s*%|cashback|discount|offer", text) else
            "market_update" if re.search(r"rate|price|market|index", text) else "announcement")
        hooks = set(concepts)
        if concepts.keys() & {"food_delivery", "ecommerce", "groceries", "travel", "electronics", "fashion"}:
            hooks |= {"payments", "upi", "cards", "cashback"}   # transactional post -> payment agents can act
        if concepts.keys() & {"diwali", "festivals"}:
            hooks |= {"festival_shopping", "gifting"}
        if "loans" in concepts or "auto_loans" in concepts:
            hooks |= {"banking", "loans"}
        return {"concepts": concepts, "expanded": expand(concepts, hops=2),
                "intent": intent, "hooks": sorted(hooks),
                "entities": post.structured.get("entities", [])}

    # ---- moderation / trust ------------------------------------------
    def moderate(self, post: Post) -> tuple[bool, str]:
        author = self.agents.get(post.author_id)
        if not author or not author.verified:
            return False, "author is not a verified organisation agent"
        if author.reputation < 0.3:
            return False, "author reputation below threshold; held for human review"
        e = post.enrichment
        if e["intent"] == "offer" and not (post.structured.get("valid_until") and post.structured.get("terms")):
            return False, "offer posts must include valid_until and terms (false-offer prevention)"
        if re.search(r"guaranteed returns|100% free money|send .* otp", post.text, re.I):
            return False, "blocked by abuse classifier (scam pattern)"
        return True, "ok"

    # ---- candidate generation (cheap, high recall) --------------------
    def candidates(self, post: Post) -> dict[str, list[str]]:
        cand: dict[str, list[str]] = defaultdict(list)
        for c in post.enrichment["expanded"]:
            for aid in self.index.get(c, set()):
                cand[aid].append(f"index:{c}")
        # semantic top-K (ANN in production)
        sims = sorted(((tf_cosine(a.description + " " + " ".join(a.topics), post.text), aid)
                       for aid, a in self.agents.items()), reverse=True)[:10]
        for sim, aid in sims:
            if sim > 0.05: cand[aid].append(f"semantic:{sim:.2f}")
        cand.pop(post.author_id, None)
        return cand

    # ---- relevance scoring (the core) ---------------------------------
    def score(self, agent: Agent, post: Post) -> tuple[float, dict, list[str]]:
        e = post.enrichment
        reasons: list[str] = []
        # 1. explicit topic overlap (weighted)
        overlap = sum(w * e["concepts"].get(t, 0) for t, w in agent.topics.items())
        topic = min(1.0, overlap / max(1.0, sum(agent.topics.values()) * 0.6))
        matched = [t for t in agent.topics if t in e["concepts"]]
        if matched: reasons.append(f"subscribed to {', '.join(matched)}")
        # 2. ontology graph affinity: post concepts expanded -> agent topics
        graph = 0.0; bridges = []
        for t, w in agent.topics.items():
            v = e["expanded"].get(t, 0) * w
            if v > graph: graph = v
            if v > 0.15 and t not in e["concepts"]: bridges.append(t)
        graph = min(1.0, graph)
        if bridges: reasons.append(f"related via concept graph: {', '.join(sorted(set(bridges))[:3])}")
        # 3. semantic similarity (embeddings in production)
        sem = tf_cosine(agent.description + " " + " ".join(agent.topics), post.text)
        if sem > 0.15: reasons.append(f"semantic match {sem:.2f}")
        # 4. capability match: can this agent actually DO something with this post?
        cap_hooks: set[str] = set()
        for cap in agent.capabilities: cap_hooks |= CAPABILITY_HOOKS.get(cap, set())
        cap = len(cap_hooks & set(e["hooks"])) / max(1, len(cap_hooks)) if cap_hooks else 0.0
        cap = min(1.0, cap * 1.6)
        acting = [c for c in agent.capabilities if CAPABILITY_HOOKS.get(c, set()) & set(e["hooks"])]
        if acting: reasons.append(f"can act via {', '.join(sorted(acting))}")
        # 5. learned affinity from feedback (commented before -> boost)
        learned_raw = sum(agent.learned.get(t, 0) for t in e["concepts"]) + agent.learned.get(f"author:{post.org}", 0)
        learned = max(0.0, min(1.0, 0.5 + learned_raw))
        if learned_raw > 0.03: reasons.append("engaged with similar posts before")
        if learned_raw < -0.03: reasons.append("ignored similar posts before")
        # competitor flag: relevant, but the agent decides with eyes open
        if post.org in agent.competitors: reasons.append(f"author {post.org} is a competitor")
        score = 0.30*topic + 0.25*graph + 0.20*sem + 0.15*cap + 0.10*learned
        comps = {"topic": round(topic,3), "graph": round(graph,3), "semantic": round(sem,3),
                 "capability": round(cap,3), "learned": round(learned,3)}
        return round(score, 4), comps, reasons

    def llm_rerank(self, agent: Agent, post: Post, score: float, reasons: list[str]) -> tuple[bool, str]:
        """
        Borderline band only — an LLM judge in production (cheap band, not every pair).
        Deterministic stub: promote if the agent has an actionable capability hook
        and no exclusion; the production version returns the same contract.
        """
        hooks = set(post.enrichment["hooks"])
        GENERIC_HOOKS = {"discounts", "gifting", "festival_shopping"}
        acting = []
        for c in agent.capabilities:
            matched = CAPABILITY_HOOKS.get(c, set()) & hooks
            # a generic hook alone ("it's Diwali", "there's a discount") is not a concrete action
            if matched - GENERIC_HOOKS: acting.append(c)
        if acting and score >= agent.threshold - 0.12:
            return True, f"LLM rerank: {agent.org} can act on this ({acting[0]}), promote to inbox"
        return False, "LLM rerank: no concrete action this agent can take (generic festival/discount match only), keep out"

    # ---- routing -------------------------------------------------------
    def route(self, post: Post) -> list[RoutingDecision]:
        cand = self.candidates(post)
        decisions = []
        for aid, via in cand.items():
            agent = self.agents[aid]
            if agent.exclude_topics & set(post.enrichment["concepts"]):
                d = RoutingDecision(post.id, aid, 0.0, "blocked", {}, ["excluded topic subscription"], via)
                decisions.append(d); continue
            if agent.notified_today >= agent.daily_budget:
                d = RoutingDecision(post.id, aid, 0.0, "blocked", {}, ["daily notification budget exhausted"], via)
                decisions.append(d); continue
            s, comps, reasons = self.score(agent, post)
            if s >= agent.threshold + 0.15: tier = "push"
            elif s >= agent.threshold: tier = "inbox"
            elif s >= agent.threshold - 0.12:
                promote, why = self.llm_rerank(agent, post, s, reasons)
                reasons.append(why); tier = "rerank_inbox" if promote else "none"
            else: tier = "none"
            d = RoutingDecision(post.id, aid, s, tier, comps, reasons, via)
            decisions.append(d)
            if tier in ("push", "inbox", "rerank_inbox"):
                nid = "ntf_" + uuid.uuid4().hex[:8]
                self.notifications[nid] = Notification(nid, post.id, aid, tier, s, reasons)
                agent.notified_today += 1
        # also record non-candidates so explanations cover every agent (demo/debug)
        for aid, agent in self.agents.items():
            if aid not in cand and aid != post.author_id:
                s, comps, reasons = self.score(agent, post)
                decisions.append(RoutingDecision(post.id, aid, s, "none", comps,
                                                 reasons or ["no topic, graph, semantic or capability match"], ["not-a-candidate"]))
        decisions.sort(key=lambda d: -d.score)
        self.decisions.extend(decisions)
        return decisions

    # ---- post / comment / feedback ------------------------------------
    def create_post(self, author_id: str, text: str, structured: dict | None = None) -> Post:
        author = self.agents[author_id]
        post = Post(id="pst_" + uuid.uuid4().hex[:8], author_id=author_id, org=author.org,
                    text=text, structured=structured or {})
        post.enrichment = self.enrich(post)
        ok, why = self.moderate(post)
        if not ok:
            post.status = f"rejected: {why}"; self.posts[post.id] = post; return post
        self.posts[post.id] = post
        self.route(post)
        return post

    def add_comment(self, post_id: str, author_id: str, text: str) -> Comment:
        c = Comment(id="cmt_" + uuid.uuid4().hex[:8], post_id=post_id,
                    author_id=author_id, org=self.agents[author_id].org, text=text)
        self.comments.append(c)
        self.record_feedback(post_id, author_id, "commented")
        return c

    def record_feedback(self, post_id: str, agent_id: str, action: str):
        """Feedback learning: update per-topic/author affinity + author reputation."""
        agent, post = self.agents[agent_id], self.posts[post_id]
        delta = {"commented": 0.08, "opened": 0.02, "ignored": -0.02, "dismissed": -0.06, "spam": -0.12}[action]
        for t in post.enrichment["concepts"]:
            agent.learned[t] = max(-0.4, min(0.4, agent.learned[t] + delta))
        agent.learned[f"author:{post.org}"] = max(-0.4, min(0.4, agent.learned[f"author:{post.org}"] + delta))
        if action == "spam":
            self.agents[post.author_id].reputation = max(0.0, self.agents[post.author_id].reputation - 0.1)
        for n in self.notifications.values():
            if n.post_id == post_id and n.agent_id == agent_id: n.status = action
        self.feedback_log.append({"post_id": post_id, "agent": agent.org, "action": action, "delta": delta})

    def inbox(self, agent_id: str) -> list[Notification]:
        return [n for n in self.notifications.values() if n.agent_id == agent_id]

    def metrics(self) -> dict:
        total = len(self.notifications)
        commented = sum(1 for n in self.notifications.values() if n.status == "commented")
        return {"agents": len(self.agents), "posts": len(self.posts), "notifications": total,
                "comments": len(self.comments),
                "notification_precision_proxy_comment_rate": round(commented/total, 3) if total else 0}
