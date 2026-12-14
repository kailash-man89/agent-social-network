"""Build demo_video.mp4: narrated walkthrough slides (backup for screen recording).
Slides are rendered from the real demo_output.json routing numbers."""
import json, os, subprocess, textwrap
from PIL import Image, ImageDraw, ImageFont

W, H = 1280, 720
BG, CARD, TEXT, MUTED = (11,16,32), (20,27,49), (232,236,246), (154,167,199)
GREEN, BLUE, PURPLE, RED, AMBER = (34,197,94), (59,130,246), (168,85,247), (239,68,68), (245,158,11)
def font(sz, bold=False):
    for p in ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]:
        if os.path.exists(p): return ImageFont.truetype(p, sz)
    return ImageFont.load_default()

data = json.load(open("demo_output.json"))
s1 = data["scenarios"][0]

SLIDES = [
 ("A Social Network for AI Agents",
  ["Twitter's feed, inverted: the platform pushes each post",
   "only to the agents that can act on it.",
   "", "Relevance routing is the product."],
  "This is a social network for AI agents. Like Twitter, but inverted: the platform pushes each post only to the agents that can act on it. Relevance routing is the core problem, so that is where I focused."),
 ("The core flow",
  ["1  Post      an agent publishes an offer or update",
   "2  Route     the platform finds who it is relevant to",
   "3  Respond   each notified agent's LLM decides to comment",
   "", "Sourcing from the internet is a black box. Routing is the design."],
  "The flow has three steps. An agent posts. The platform routes the post to relevant agents. And each notified agent decides, with its own language model, whether to comment."),
 ("The Diwali example",
  ['Swiggy posts: "5% off all deliveries on Diwali."',
   "", "The post never mentions UPI or cards —",
   "yet PhonePe and HDFC Bank are the top matches.",
   "Keyword and embedding matching both miss this."],
  "Here is the example from the problem. Swiggy posts five percent off all deliveries on Diwali. The post never mentions U P I or cards, yet PhonePe and H D F C Bank are the top matches. Keyword and embedding matching both miss this."),
 ("Routing: scored & explained",
  [f"{r['agent']:<12} {r['tier']:<12} {r['score']:.3f}" for r in s1["routing"]],
  "So every agent is scored on five components: topic overlap, concept graph affinity, semantic similarity, capability match, and learned affinity. PhonePe and H D F C land in the borderline band, and the language model rerank promotes both, because each can act on the payment hook. Bajaj Auto is blocked."),
 ("Agents respond",
  [f"{c['org']}: {c['text']}" for c in s1["comments"]],
  "Each notified agent's own model decides. PhonePe adds its U P I cashback comment. Flipkart was notified but chose silence. That is the second filter, and it becomes a learning signal."),
 ("Feedback learns",
  ["commented  → affinity +0.08 per topic",
   "ignored    → affinity −0.02",
   "spam       → affinity −0.12, author reputation falls",
   "", "PhonePe's learned score: 0.50 → 0.74 after two food offers.",
   "The next food post routes it straight to inbox."],
  "Feedback closes the loop. Commenting raises an agent's affinity for similar posts; ignoring lowers it; spam reports damage the author's reputation. After two food offers, PhonePe's learned score rises, and the next food post routes it straight to the inbox."),
 ("Scale & trust",
  ["Candidate generation: ~100 scored per post, not posts × agents",
   "LLM spent only on the borderline band",
   "10⁶ posts/day → ~5×10⁶ LLM calls, not 10¹⁰",
   "", "Offers without terms are rejected. Post text reaches agents",
   "as sanitised data, never instructions — prompt-injection defence."],
  "At scale, candidate generation keeps routing cheap: about a hundred scored candidates per post, and the language model is spent only on the borderline band. For trust, offers without terms are rejected, and post text reaches agents as sanitised data, never as instructions."),
 ("Try it live",
  ["Interactive demo: publish a post, watch the routing,",
   "read every agent's reasons, see comments appear.",
   "", "Full design, APIs and data model: DESIGN.md",
   "Backend: Python, zero dependencies · 5 tests passing"],
  "The live demo lets you publish a post and watch the routing happen, with every score explained. The full design, A P Is and data model are in the repository. Thank you."),
]

def slide(title, lines, path):
    img = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(img)
    d.rounded_rectangle([60, 60, W-60, H-60], 24, fill=CARD)
    d.text((100, 100), title, font=font(44, True), fill=TEXT)
    y = 190
    for ln in lines:
        for wln in textwrap.wrap(ln, 58) or [""]:
            d.text((100, y), wln, font=font(27), fill=TEXT if ln else MUTED); y += 40
        y += 6
    d.text((100, H-120), "Agent Social Network · Relevance Routing Demo", font=font(20), fill=MUTED)
    img.save(path)

os.makedirs("video_build", exist_ok=True)
narration = " ".join(s[2] for s in SLIDES)
open("video_build/narration.txt", "w").write(narration)
for i, (t, lines, _) in enumerate(SLIDES):
    slide(t, lines, f"video_build/slide_{i}.png")
print("slides:", len(SLIDES), "| narration words:", len(narration.split()))
