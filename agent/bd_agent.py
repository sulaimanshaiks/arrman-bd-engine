"""
Arrman Digital Services - Fractional CDO & AI ERP BD Agent
100% Free Tier | Zhipu GLM + Groq Qwen | Real OSM Leads | Max 5 Emails/Day
FILE: agent/bd_agent.py
"""

import csv
import html
import json
import os
import re
import smtplib
import subprocess
import time
import urllib.parse
import urllib.error
import urllib.request
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import markdown

# ===========================================================================
# CONFIG
# ===========================================================================
LEADS_CSV   = "leads/contacted_log.csv"
BRIEFING_MD = "leads/latest-briefing.md"
REPORT_JSON = "leads/daily_report.json"
QUOTA_JSON  = "leads/.ai_quota.json"
EMAIL_QUOTA = "leads/.email_quota.json"
STATE_JSON  = "leads/.agent_state.json"
REEL_MP4    = "leads/daily_reel.mp4"

LEADS_PER_RUN       = 3
DAILY_AI_LIMIT      = 150
SLEEP_BETWEEN_CALLS = 10
EXCLUDED_CAP        = 50

# Hard cap for your own mailbox: max 5 emails per day
MAX_EMAILS_PER_DAY  = 5

# Zhipu / Z.ai (Primary Chinese AI)
Z_AI_BASE_URL = (os.environ.get("Z_AI_BASE_URL") or "https://api.z.ai/api/paas/v4").strip()
Z_AI_MODELS = [
    m.strip() for m in (os.environ.get("Z_AI_MODELS") or "glm-4.7-flash,glm-4-flash").split(",")
    if m.strip()
]

# Groq (Fallback Chinese Qwen / Llama)
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GROQ_MODELS = [
    m.strip() for m in (os.environ.get("GROQ_MODELS") or "qwen/qwen3-32b,llama-3.3-70b-versatile").split(",")
    if m.strip()
]

# Own Email SMTP (defaults to standard cPanel webmail)
SMTP_HOST = (os.environ.get("SMTP_HOST") or "mail.armandigitalservices.com").strip()
SMTP_PORT = int((os.environ.get("SMTP_PORT") or "465").strip() or "465")

# ===========================================================================
# HELPERS
# ===========================================================================
def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default
    return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def load_logged_companies():
    logged = set()
    if os.path.exists(LEADS_CSV):
        with open(LEADS_CSV, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                name = (row.get("company_name") or "").strip().lower()
                if name:
                    logged.add(name)
    return logged


def count_total_leads():
    if not os.path.exists(LEADS_CSV):
        return 0
    with open(LEADS_CSV, "r", encoding="utf-8") as f:
        return max(0, sum(1 for _ in f) - 1)


def ai_quota_ok():
    today = datetime.now().strftime("%Y-%m-%d")
    q = load_json(QUOTA_JSON, {})
    used = int(q.get(today, 0))
    if used >= DAILY_AI_LIMIT:
        print(f"[quota] AI limit reached {used}/{DAILY_AI_LIMIT}")
        return False
    save_json(QUOTA_JSON, {today: used + 1})
    return True


def email_quota_ok():
    today = datetime.now().strftime("%Y-%m-%d")
    q = load_json(EMAIL_QUOTA, {})
    used = int(q.get(today, 0))
    if used >= MAX_EMAILS_PER_DAY:
        print(f"[email-quota] cap reached {used}/{MAX_EMAILS_PER_DAY}")
        return False
    return True


def email_quota_consume():
    today = datetime.now().strftime("%Y-%m-%d")
    q = load_json(EMAIL_QUOTA, {})
    q[today] = int(q.get(today, 0)) + 1
    save_json(EMAIL_QUOTA, q)


# ===========================================================================
# CHINESE AI CALLER (Zhipu GLM + Groq Qwen)
# ===========================================================================
def openai_chat(base_url, model, api_key, prompt, temperature=0.3):
    if not api_key:
        return None
    url = f"{base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "ArrmanBD/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")[:300]
        print(f"[ai] {model} HTTP {e.code}: {body}")
        return None
    except Exception as e:
        print(f"[ai] {model} failed: {e}")
        return None


def generate_with_fallback(prompt, temperature=0.3):
    z_key = (os.environ.get("Z_AI_API_KEY") or "").strip()
    for model in Z_AI_MODELS:
        out = openai_chat(Z_AI_BASE_URL, model, z_key, prompt, temperature)
        if out:
            print(f"[ai] success via Zhipu {model}")
            return out

    g_key = (os.environ.get("GROQ_API_KEY") or "").strip()
    for model in GROQ_MODELS:
        out = openai_chat(GROQ_BASE_URL, model, g_key, prompt, temperature)
        if out:
            print(f"[ai] success via Groq {model}")
            return out

    print("[ai] all providers failed")
    return None


# ===========================================================================
# REAL LEAD DISCOVERY: OpenStreetMap Overpass + Website Contact Crawler
# ===========================================================================
# ===========================================================================
# SMART LEAD DISCOVERY: Live .com.my SME Search + Contact Crawler
# ===========================================================================
# ===========================================================================
# SMART LEAD DISCOVERY: OSM Sdn Bhd Filter + Website Contact Crawler
# ===========================================================================
OVERPASS_URL = "https://overpass-api.de/api/interpreter"

# Covers Klang Valley, Putrajaya, Shah Alam, Penang, Johor Bahru
MY_BBOX = "1.40,100.20,5.60,103.90"

EXCLUDE_NAME_WORDS = [
    "government", "kerajaan", "majlis", "jabatan", "kementerian", "pejabat",
    "kompleks", "sekolah", "universiti", "hospital", "klinik", "masjid",
    "surau", "kuil", "temple", "church", "police", "balai", "bomba",
    "perbadanan", "lembaga", "tabung", "yayasan", "cinema", "cineplex",
    "gsc", "tgv", "tokio marine", "insurance", "takaful", "bank", "maybank",
    "cimb", "public bank", "rhb", "hong leong", "ambank", "alliance", "affin",
    "bank islam", "muamalat", "bsn", "petronas", "shell", "petron", "caltex",
    "mcdonald", "kfc", "starbucks", "tealive", "zus", "7-eleven", "99 speedmart",
    "mydin", "giant", "tesco", "lotus", "aeon", "ikea", "l'es copaque"
]

TARGET_KEYWORDS = [
    "logistic", "freight", "transport", "fleet", "warehouse", "supply chain",
    "cold chain", "engineering", "industrial", "manufacturing", "fabrication",
    "contractor", "construction", "consulting", "accounting", "audit",
    "software", "erp", "it solution", "technology", "distribution", "trading"
]

CITY_HINTS = [
    "Kuala Lumpur", "Shah Alam", "Petaling Jaya", "Subang", "Klang", "Penang",
    "Georgetown", "Johor Bahru", "Putrajaya", "Cyberjaya", "Selangor", "Puchong",
    "Cheras", "Seremban", "Melaka", "Rawang", "Kajang", "Bangi"
]


def fetch_osm_sdn_bhd(limit=200):
    query = f"""
    [out:json][timeout:25];
    (
      nwr["name"~"Sdn|Enterprise|Trading|Services",i]["office"]({MY_BBOX});
      nwr["name"~"Sdn|Enterprise|Trading|Services",i]["industrial"]({MY_BBOX});
      nwr["name"~"Sdn|Enterprise|Trading|Services",i]["warehouse"]({MY_BBOX});
      nwr["name"~"Sdn|Enterprise|Trading|Services",i]["craft"]({MY_BBOX});
    );
    out center {limit};
    """
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    req = urllib.request.Request(
        OVERPASS_URL,
        data=data,
        headers={"User-Agent": "ArrmanBD/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
            return raw.get("elements", [])
    except Exception as e:
        print("[osm] failed:", e)
        return []


def is_bad_company(name):
    low = name.lower()
    return any(w in low for w in EXCLUDE_NAME_WORDS)


def crawl_sme_site(base_url):
    """Visit homepage + contact/about pages to extract email, phone, city, and vertical."""
    if not base_url:
        return "", "", "Malaysia", "Commercial SME"
    if not base_url.startswith("http"):
        base_url = "https://" + base_url

    parsed = urllib.parse.urlparse(base_url)
    root = f"{parsed.scheme}://{parsed.netloc}"
    pages = [root, f"{root}/contact", f"{root}/contact-us", f"{root}/about", f"{root}/about-us"]
    headers = {"User-Agent": "Mozilla/5.0 (compatible; ArrmanBD/1.0)"}

    all_text = ""
    emails, phones = [], []

    for u in pages:
        try:
            req = urllib.request.Request(u, headers=headers)
            with urllib.request.urlopen(req, timeout=7) as resp:
                raw = resp.read(150000).decode("utf-8", errors="ignore")
                text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
                all_text += " " + text
                for e in re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", text):
                    if not re.search(r"\.(png|jpg|jpeg|gif|webp|svg)$", e, re.I) and not e.startswith("noreply"):
                        emails.append(e.lower())
                for p in re.findall(r"(?:\+?60[\s\-]?\d[\d\s\-]{7,12}|\b0[3-9][\s\-]?\d{3,4}[\s\-]?\d{4}\b)", text):
                    if len(re.sub(r"\D", "", p)) >= 9:
                        phones.append(re.sub(r"\s+", " ", p).strip())
        except Exception:
            continue

    city = "Malaysia"
    for c in CITY_HINTS:
        if c.lower() in all_text.lower():
            city = c
            break

    txt = all_text.lower()
    if any(k in txt for k in ["logistic", "freight", "fleet", "transport", "warehouse", "cold chain", "supply chain"]):
        vertical = "Logistics / Supply Chain"
    elif any(k in txt for k in ["engineering", "industrial", "manufacturing", "fabrication", "contractor", "construction"]):
        vertical = "Engineering / Industrial"
    elif any(k in txt for k in ["accounting", "audit", "consulting", "software", "erp", "it solution", "technology"]):
        vertical = "Professional Services / IT"
    else:
        vertical = "Commercial SME"

    email = next((e for e in emails if not e.endswith(".png")), "")
    phone = phones[0] if phones else ""
    return email, phone, city, vertical


def discover_malaysian_leads(logged_companies):
    raw_elements = fetch_osm_sdn_bhd(250)
    candidates = []
    seen_names = set()

    for el in raw_elements:
        tags = el.get("tags", {})
        name = (tags.get("name") or "").strip()
        if not name or len(name) < 4:
            continue
        low = name.lower()
        if low in logged_companies or low in seen_names or is_bad_company(name):
            continue

        tag_text = " ".join(str(v) for v in tags.values()).lower()
        if not any(k in tag_text for k in TARGET_KEYWORDS) and "sdn" not in low:
            continue

        seen_names.add(low)
        website = (tags.get("website") or tags.get("contact:website") or "").strip()
        phone = (tags.get("phone") or tags.get("contact:phone") or "").strip()
        email = (tags.get("email") or tags.get("contact:email") or "").strip()
        city = (tags.get("addr:city") or tags.get("addr:state") or "Malaysia").strip()

        candidates.append({
            "company_name": name,
            "vertical": (tags.get("office") or tags.get("industrial") or tags.get("craft") or "Commercial SME").title(),
            "city": city,
            "website": website,
            "phone": phone,
            "email": email,
        })

        if len(candidates) >= 18:
            break

    # Enrich with website crawl and rank by completeness
    enriched = []
    for c in candidates:
        if c["website"]:
            em, ph, city, vert = crawl_sme_site(c["website"])
            if em and not c["email"]:
                c["email"] = em
            if ph and not c["phone"]:
                c["phone"] = ph
            if city != "Malaysia":
                c["city"] = city
            if vert != "Commercial SME":
                c["vertical"] = vert

        # Skip if no useful way to contact (no email, no phone, and no website)
        if not c["email"] and not c["phone"] and not c["website"]:
            continue

        c["linkedin_search"] = (
            "https://www.linkedin.com/search/results/companies/?keywords="
            + urllib.parse.quote_plus(c["company_name"])
        )
        c["trigger_reason"] = (
            f"Malaysian Sdn Bhd/SME in {c['vertical']} ({c['city']}); "
            "evaluate LHDN e-Invoicing readiness and operational bottlenecks."
        )
        enriched.append(c)

        if len(enriched) >= LEADS_PER_RUN:
            break

    print(f"[discover] qualified Sdn Bhd SMEs: {len(enriched)}")
    return enriched[:LEADS_PER_RUN]
# ===========================================================================
# CSV LOG
# ===========================================================================
def append_leads_to_csv(leads):
    os.makedirs(os.path.dirname(LEADS_CSV), exist_ok=True)
    exists = os.path.exists(LEADS_CSV)
    today = datetime.now().strftime("%Y-%m-%d")
    fields = ["date_found", "company_name", "vertical", "city", "website", "phone", "email", "status"]
    with open(LEADS_CSV, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        if not exists:
            writer.writeheader()
        for lead in leads:
            writer.writerow({
                "date_found": today,
                "company_name": lead.get("company_name", ""),
                "vertical": lead.get("vertical", ""),
                "city": lead.get("city", ""),
                "website": lead.get("website", ""),
                "phone": lead.get("phone", ""),
                "email": lead.get("email", ""),
                "status": "READY_FOR_OUTREACH",
            })


# ===========================================================================
# BRIEFING + SCRIPTS GENERATION
# ===========================================================================
def build_empty_briefing(reason="No new leads today."):
    return f"""### SECTION A: DAILY CALL SHEET & OUTREACH SCRIPTS
{reason}

### SECTION B: LINKEDIN_POST_START
No post generated today.
### LINKEDIN_POST_END

### SECTION C: 30-SECOND TIKTOK / REEL SCRIPT
No script generated today.
"""


def generate_briefing_and_post(leads):
    if not ai_quota_ok():
        return build_empty_briefing("Daily AI quota guard triggered.")

    prompt = f"""
You are the Executive Assistant to Sulaiman Shaik, Principal Consultant at
Arrman Digital Services (armandigitalservices.com, Putrajaya, Malaysia).
Sulaiman has 25+ years leading digital, IoT, AI, and SAP/Perfex ERP transformations
at Axiata, Huawei, Nokia Siemens, U Mobile, DiGi, and Urban Miner.
He offers Fractional CDO and AI-Powered ERP for Malaysian SMEs.

STRICT TONE:
- Calm, experienced Malaysian executive speaking peer-to-peer to a Managing Director.
- No hype buzzwords ("game-changer", "unlock", "bulletproof", "delve", no exclamation marks).
- Do not mention RM15,000 pricing in cold outreach.

Today's Leads:
{json.dumps(leads, indent=2)}

Return clean Markdown with:

### SECTION A: DAILY CALL SHEET & OUTREACH SCRIPTS
1. Table: Company | Vertical & City | Phone | Email | Why Call Today
2. Per company: Cold Email (Subject + 3 short paras, signed Sulaiman Shaik, Principal Consultant, Arrman Digital Services | +60 19-201 7019), 15-sec Phone Opener, WhatsApp/LinkedIn DM (<50 words).

### SECTION B: LINKEDIN_POST_START
One authoritative LinkedIn post (120-180 words, max 3 hashtags) on ERP, LHDN e-Invoicing, or SME operational bottlenecks.
### LINKEDIN_POST_END

### SECTION C: 30-SECOND TIKTOK / REEL SCRIPT
30-second spoken script: Hook, 3 points, CTA.
"""
    out = generate_with_fallback(prompt, temperature=0.35)
        if out:
        return out

    # Local fallback if all AI providers fail
    rows = "\n".join(
        f"| {l.get('company_name')} | {l.get('vertical')} & {l.get('city')} | {l.get('phone') or 'Check website'} | {l.get('email') or 'Check website'} | [LinkedIn Search]({l.get('linkedin_search','')}) |"
        for l in leads
    )
    first = leads[0] if leads else {}
    return f"""### SECTION A: DAILY CALL SHEET & OUTREACH SCRIPTS

| Company | Vertical & City | Phone | Email | LinkedIn Lookup |
|---|---|---|---|---|
{rows}

#### Outreach for {first.get('company_name','Lead')}
- **Cold Email Subject:** Operational efficiency and LHDN e-Invoicing readiness for {first.get('company_name','your team')}
- **Body:** Hi, I noticed {first.get('company_name','your company')} operates in {first.get('vertical','Malaysia')}. With LHDN e-Invoicing and tightening margins, many Malaysian SMEs are reviewing ERP and back-office workflows. I have spent 25+ years leading digital and ERP transformations at Axiata, Huawei, and U Mobile. Would you be open to a brief 15-minute peer conversation on your current operational bottlenecks? — Sulaiman Shaik, Principal Consultant, Arrman Digital Services | +60 19-201 7019
- **15-Sec Phone Opener:** Hi, am I speaking with the Managing Director? I am Sulaiman from Arrman Digital Services. We help Malaysian {first.get('vertical','SME')} companies streamline operations and prepare for LHDN e-Invoicing without disrupting daily work. Do you have 15 minutes this week?
- **WhatsApp / LinkedIn DM:** Hi, Sulaiman here from Arrman Digital Services. Helping Malaysian SMEs with AI-powered ERP and LHDN e-Invoicing readiness. Worth a 15-minute chat on current bottlenecks?

### SECTION B: LINKEDIN_POST_START
Most Malaysian SME owners I speak with are not worried about AI hype. They are worried about LHDN e-Invoicing deadlines, month-end closing taking two weeks, and disconnected inventory spreadsheets. Having led digital and ERP programmes across telcos and large enterprises for 25 years, the lesson is the same: fix the workflow first, then automate. If your finance and ops teams are still reconciling manually, the bottleneck is not effort—it is system design. — Sulaiman Shaik
### LINKEDIN_POST_END

### SECTION C: 30-SECOND TIKTOK / REEL SCRIPT
Hook: If your Malaysian SME is still doing manual invoicing before LHDN e-Invoicing kicks in, you are creating hidden costs.
Point 1: Disconnected spreadsheets slow down month-end closing.
Point 2: AI-powered ERP does not mean ripping out your current team; it removes repetitive reconciliation.
Point 3: Start with one bottleneck—invoicing, fleet, or inventory—and fix it in 30 days.
CTA: Follow for practical Malaysian SME operational breakdowns, or message me for a 15-minute peer chat.
"""

def generate_email_drafts(leads):
    """Create .eml draft files for human review (not sent automatically)."""
    os.makedirs("leads/email_drafts", exist_ok=True)
    drafts = []
    for i, lead in enumerate(leads):
        email = lead.get("email", "")
        if not email:
            continue
        prompt = f"""
Write a concise, peer-to-peer cold email to the Managing Director of {lead['company_name']} ({lead['vertical']} in {lead['city']}).
Context: Sulaiman Shaik, Fractional CDO & AI-Powered ERP consultant (25+ years at Axiata, Huawei, U Mobile).
Trigger: LHDN e-Invoicing compliance & operational efficiency.
Tone: Calm, experienced Malaysian executive. No buzzwords, no exclamation marks.
Include: Subject line + 3 short paragraphs + signature.
"""
        body = generate_with_fallback(prompt, temperature=0.3) or ""
        draft_path = f"leads/email_drafts/draft_{i+1}_{lead['company_name'].replace(' ', '_')}.eml"
        with open(draft_path, "w", encoding="utf-8") as f:
            f.write(f"To: {email}\nSubject: [DRAFT - REVIEW] {lead['company_name']}\n\n{body}")
        drafts.append(draft_path)
    return drafts
def extract_between(text, start_marker, end_marker):
    m = re.search(re.escape(start_marker) + r"\s*(.*?)\s*" + re.escape(end_marker), text, re.DOTALL)
    return m.group(1).strip() if m else ""


# ===========================================================================
# AUTO 30-SECOND MP4 REEL GENERATOR (Free, No GPU)
# ===========================================================================
def generate_reel_video(script_text):
    if not script_text or script_text.lower().startswith("no script"):
        return "Skipped (no script)"
    try:
        import asyncio
        import edge_tts
        from PIL import Image, ImageDraw, ImageFont
    except Exception as e:
        print("[video] libs missing:", e)
        return f"Skipped (missing libs: {e})"

    try:
        os.makedirs("leads", exist_ok=True)
        mp3_path = "leads/reel_audio.mp3"

        async def synth():
            voice = "en-MY-OsmanNeural"
            comm = edge_tts.Communicate(script_text[:900], voice)
            await comm.save(mp3_path)

        asyncio.run(synth())

        probe = subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", mp3_path
        ]).decode().strip()
        duration = max(5.0, float(probe or "25"))

        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", script_text) if s.strip()]
        chunks = sentences[:6] or ["Arrman Digital Services"]
        per = duration / max(1, len(chunks))

        frames = []
        for i, chunk in enumerate(chunks):
            img = Image.new("RGB", (1080, 1920), (17, 24, 39))
            draw = ImageDraw.Draw(img)
            try:
                font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 64)
            except Exception:
                font = ImageFont.load_default()
            draw.text((80, 200), "ARRMAN DIGITAL SERVICES", fill=(156, 163, 175), font=font)
            words = chunk.split()
            lines, line = [], ""
            for w in words:
                if len((line + " " + w).strip()) > 26:
                    lines.append(line.strip())
                    line = w
                else:
                    line = (line + " " + w).strip()
            if line:
                lines.append(line)
            y = 700
            for ln in lines[:10]:
                draw.text((80, y), ln, fill=(255, 255, 255), font=font)
                y += 90
            fp = f"leads/frame_{i}.png"
            img.save(fp)
            frames.append((fp, per))

        concat_txt = "leads/concat.txt"
        with open(concat_txt, "w") as f:
            for fp, sec in frames:
                f.write(f"file '{os.path.basename(fp)}'\n")
                f.write(f"duration {sec:.2f}\n")
            f.write(f"file '{os.path.basename(frames[-1][0])}'\n")

        cmd = [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0", "-i", concat_txt,
            "-i", mp3_path,
            "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", REEL_MP4
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("[video] created", REEL_MP4)
        return "Generated leads/daily_reel.mp4"
    except Exception as e:
        print("[video] error:", e)
        return f"Failed ({e})"


# ===========================================================================
# EMAIL BRIEFING TO YOURSELF (Own SMTP, Max 5/day)
# ===========================================================================
def send_briefing_email(md_content, video_status):
    sender   = (os.environ.get("SMTP_EMAIL") or "").strip()
    password = (os.environ.get("SMTP_PASSWORD") or "").strip()
    if not sender or not password:
        print("[email] SMTP_EMAIL or SMTP_PASSWORD missing; skipping.")
        return "Skipped (no SMTP creds)"

    if not email_quota_ok():
        return "Skipped (daily 5-email cap reached)"

    today = datetime.now().strftime("%d %b %Y")
    header = f"**Video Reel:** {video_status}\n\n"
    full_md = header + md_content
    html_body = markdown.markdown(full_md, extensions=["tables", "fenced_code"])

    styled = f"""
<html><body style="font-family:Arial,sans-serif;color:#1f2937;line-height:1.6;max-width:760px;margin:auto;padding:20px;">
<div style="border-bottom:2px solid #111827;padding-bottom:10px;margin-bottom:20px;">
<h2>Arrman Digital Services — Daily Call Sheet</h2>
<p style="color:#6b7280;font-size:14px;">Prepared for Sulaiman Shaik • {today}</p>
</div>{html_body}</body></html>
"""
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Arrman Call Sheet — {today}"
    msg["From"]    = f"Sulaiman Shaik (Arrman BD) <{sender}>"
    msg["To"]      = sender
    msg.attach(MIMEText(full_md, "plain", "utf-8"))
    msg.attach(MIMEText(styled, "html", "utf-8"))

    try:
        if SMTP_PORT == 465:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=30) as s:
                s.login(sender, password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as s:
                s.starttls()
                s.login(sender, password)
                s.send_message(msg)
        email_quota_consume()
        print(f"[email] sent via {SMTP_HOST}:{SMTP_PORT} to {sender}")
        return "Sent"
    except Exception as e:
        print("[email] failed:", e)
        return f"Failed ({e})"


# ===========================================================================
# DAILY REPORT
# ===========================================================================
def write_report(leads, video_status, email_status):
    report = {
        "run_time": datetime.now().isoformat(timespec="seconds"),
        "leads_discovered_today": len(leads),
        "total_leads_logged": count_total_leads(),
        "video": video_status,
        "email": email_status,
    }
    save_json(REPORT_JSON, report)
    print("[report]", json.dumps(report, indent=2))


# ===========================================================================
# MAIN
# ===========================================================================
def main():
    logged = load_logged_companies()
    print(f"[main] logged={len(logged)}")

    leads = discover_malaysian_leads(logged)
    print(f"[main] discovered={len(leads)}")

    if leads:
        append_leads_to_csv(leads)
        time.sleep(SLEEP_BETWEEN_CALLS)
        briefing = generate_briefing_and_post(leads)
        time.sleep(SLEEP_BETWEEN_CALLS)
        draft_paths = generate_email_drafts(leads)
        if draft_paths:
            draft_list = "\n".join(f"- `{p}`" for p in draft_paths)
            briefing += f"\n\n### SECTION D: EMAIL DRAFTS READY FOR YOUR REVIEW\n{draft_list}\n"
    else:
        briefing = build_empty_briefing()

    video_status = "Skipped (script ready in email; record on phone)"

    os.makedirs("leads", exist_ok=True)
    with open(BRIEFING_MD, "w", encoding="utf-8") as f:
        f.write(briefing)

    email_status = send_briefing_email(briefing, video_status)
    write_report(leads, video_status, email_status)
    print("BD Agent completed successfully.")


if __name__ == "__main__":
    main()
