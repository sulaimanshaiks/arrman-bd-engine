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
DDG_URL = "https://html.duckduckgo.com/html/"
BING_URL = "https://www.bing.com/search"

# Queries targeting private Malaysian SMEs (Sdn Bhd) in your 3 core verticals
SEARCH_QUERIES = [
    'site:.com.my "Sdn Bhd" "logistics" OR "freight" "Klang" OR "Shah Alam" "contact"',
    'site:.com.my "Sdn Bhd" "engineering" OR "industrial" "Penang" OR "Selangor" "email"',
    'site:.com.my "Sdn Bhd" "accounting" OR "consulting" OR "ERP" "Kuala Lumpur" "contact us"',
    'site:.com.my "Sdn Bhd" "manufacturing" OR "distribution" "Johor" OR "Malaysia" "email"',
]

BLOCKED_DOMAINS = [
    "gov.my", "edu.my", "org.my", "linkedin.com", "facebook.com", "instagram.com",
    "jobstreet.com", "mudah.my", "yellowpages", "wikipedia.org", "blogspot.",
    "wordpress.com", "thestar.com", "malaymail.com", "theedgemalaysia.com",
    "nst.com.my", "freemalaysiatoday.com", "bernama.com", "tripadvisor.",
    "shopee.", "lazada.", "grab.com", "myeg.com.my", "petronas.com", "tnb.com.my",
    "telekom.com.my", "maybank", "cimb", "axiata", "umobile", "digi.com", "maxis.com",
    "prasarana", "kwsp.gov", "perodua", "proton", "simedarby", "ioigroup"
]

CITY_HINTS = [
    "Kuala Lumpur", "Shah Alam", "Petaling Jaya", "Subang", "Klang", "Penang",
    "Georgetown", "Johor Bahru", "Putrajaya", "Cyberjaya", "Selangor", "Puchong",
    "Cheras", "Seremban", "Melaka"
]


def decode_ddg_link(href):
    """Extract real target URL from DuckDuckGo redirect link."""
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    if "uddg=" in href:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
        return urllib.parse.unquote(qs.get("uddg", [""])[0])
    return href


def search_web_sme_urls(query):
    """Run DuckDuckGo HTML search (with Bing fallback) and return candidate URLs."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    }
    # 1) DuckDuckGo HTML
    try:
        data = urllib.parse.urlencode({"q": query}).encode("utf-8")
        req = urllib.request.Request(DDG_URL, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
        links = re.findall(r'class="result__a"[^>]*href="([^"]+)"', body)
        urls = [decode_ddg_link(html.unescape(l)) for l in links]
        urls = [u for u in urls if u.startswith("http")]
        if urls:
            return urls
    except Exception as e:
        print("[search] DDG failed:", e)

    # 2) Bing fallback
    try:
        url = f"{BING_URL}?{urllib.parse.urlencode({'q': query})}"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
        links = re.findall(r'<h2><a href="(https?://[^"]+)"', body)
        return links
    except Exception as e:
        print("[search] Bing failed:", e)
        return []


def is_blocked_url(url, title=""):
    low = url.lower()
    if any(b in low for b in BLOCKED_DOMAINS):
        return True
    # Exclude public-listed Berhad giants; keep Sdn Bhd SMEs
    if re.search(r"\bBerhad\b", title, re.I) or re.search(r"\bBhd\b", title, re.I) and not re.search(r"Sdn\.?\s*Bhd", title, re.I):
        return True
    return False


def crawl_sme_site(base_url, fallback_title=""):
    """Visit homepage + /contact + /about to extract real email, +60 phone, company name, city."""
    parsed = urllib.parse.urlparse(base_url)
    root = f"{parsed.scheme}://{parsed.netloc}"
    pages = [root, f"{root}/contact", f"{root}/contact-us", f"{root}/about"]
    headers = {"User-Agent": "Mozilla/5.0 (compatible; ArrmanBD/1.0)"}

    title = fallback_title
    all_text = ""
    emails, phones = [], []

    for idx, u in enumerate(pages):
        try:
            req = urllib.request.Request(u, headers=headers)
            with urllib.request.urlopen(req, timeout=7) as resp:
                raw = resp.read(150000).decode("utf-8", errors="ignore")
                text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
                all_text += " " + text
                if idx == 0:
                    t_match = re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S)
                    if t_match:
                        title = re.sub(r"\s+", " ", t_match.group(1)).strip()
                for e in re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", text):
                    if not re.search(r"\.(png|jpg|jpeg|gif|webp|svg)$", e, re.I) and not e.startswith("noreply"):
                        emails.append(e.lower())
                for p in re.findall(r"(?:\+?60[\s\-]?\d[\d\s\-]{7,12}|\b0[3-9][\s\-]?\d{3,4}[\s\-]?\d{4}\b)", text):
                    if len(re.sub(r"\D", "", p)) >= 9:
                        phones.append(re.sub(r"\s+", " ", p).strip())
        except Exception:
            continue

    # Clean company name from page title
    company_name = re.split(r"[|\-–—:]", title)[0].strip() if title else ""
    if len(company_name) < 3:
        company_name = parsed.netloc.replace("www.", "").split(".")[0].title()

    # Detect city
    city = "Malaysia"
    for c in CITY_HINTS:
        if c.lower() in all_text.lower():
            city = c
            break

    # Classify vertical
    txt = (all_text + " " + company_name).lower()
    if any(k in txt for k in ["logistic", "freight", "fleet", "transport", "warehouse", "cold chain"]):
        vertical = "Logistics / Fleet"
    elif any(k in txt for k in ["engineering", "industrial", "manufacturing", "fabrication", "contractor"]):
        vertical = "Engineering / Industrial"
    elif any(k in txt for k in ["account", "audit", "consult", "legal", "erp", "software", "it solution"]):
        vertical = "Professional Services / IT"
    else:
        vertical = "Commercial SME"

    email = next((e for e in emails if not e.endswith(".png")), "")
    phone = phones[0] if phones else ""

    return {
        "company_name": company_name,
        "vertical": vertical,
        "city": city,
        "website": root,
        "phone": phone,
        "email": email,
        "title": title,
    }


def discover_malaysian_leads(logged_companies):
    """Find real Malaysian Sdn Bhd SMEs with live websites and contact info."""
    leads = []
    seen_domains = set()

    for query in SEARCH_QUERIES:
        urls = search_web_sme_urls(query)
        for raw_url in urls:
            parsed = urllib.parse.urlparse(raw_url)
            domain = parsed.netloc.lower().replace("www.", "")
            if not domain or domain in seen_domains:
                continue
            if is_blocked_url(raw_url):
                continue
            seen_domains.add(domain)

            info = crawl_sme_site(raw_url)
            if is_blocked_url(info["website"], info.get("title", "")):
                continue
            name_low = info["company_name"].strip().lower()
            if not name_low or name_low in logged_companies:
                continue
            # Require at least phone or email to be useful
            if not info["email"] and not info["phone"]:
                continue

            info["trigger_reason"] = (
                f"Malaysian SME in {info['vertical']} ({info['city']}); "
                "likely evaluating LHDN e-Invoicing readiness and operational efficiency."
            )
            leads.append(info)
            print(f"[discover] qualified: {info['company_name']} | {info['phone']} | {info['email']}")
            if len(leads) >= LEADS_PER_RUN:
                return leads

    return leads[:LEADS_PER_RUN]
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
    return out or build_empty_briefing("AI returned empty response.")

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

    tiktok_script = extract_between(
        briefing, "### SECTION C: 30-SECOND TIKTOK / REEL SCRIPT", "### END"
    ) or briefing

    video_status = "Skipped (script ready in email; record on phone)"

    os.makedirs("leads", exist_ok=True)
    with open(BRIEFING_MD, "w", encoding="utf-8") as f:
        f.write(briefing)

    email_status = send_briefing_email(briefing, video_status)
    write_report(leads, video_status, email_status)
    print("BD Agent completed successfully.")


if __name__ == "__main__":
    main()
