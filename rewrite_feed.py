import os, re, json, time, html as H
import urllib.parse
import io
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from urllib.parse import urlparse, urljoin, parse_qs
import feedparser, requests, trafilatura
from bs4 import BeautifulSoup
import openai

BASE = os.path.dirname(os.path.abspath(__file__))
FEEDS_FILE = os.path.join(BASE, "feeds.txt")
SEEN_FILE = os.path.join(BASE, "seen.json")

MAX_PER_RUN = int(os.getenv("MAX_PER_RUN", "3"))
MIN_SOURCE_CHARS = 100
CATEGORY_ID = int(os.getenv("CATEGORY_ID", "0") or 0)
UA = "Mozilla/5.0 (compatible; DelhiAutoNewsBot/1.0)"

WP_URL = "https://ncradarsh.com/wp-json/wp/v2/posts"
WP_MEDIA = "https://ncradarsh.com/wp-json/wp/v2/media"
WP_AUTH = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])

GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

if not GEMINI_KEY:
    raise Exception("GEMINI_API_KEY missing!")

gemini_client = openai.OpenAI(
    api_key=GEMINI_KEY,
    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
)

PROMPT = """You are an automotive news editor writing for Times of NCR (Delhi/NCR).
Read the source text and write a detailed, factual news article in **Hindi (Devanagari)** that connects the automotive news to **Delhi/NCR readers**.

Focus on:
- If a car/bike is launched: mention its price in Delhi/NCR (ex-showroom/on-road if available), availability, and features.
- If it's a top-selling vehicle: mention why it's popular in Delhi/NCR (fuel type, traffic, mileage, price).
- If it's a 2026 trend/ranking: mention which bikes/cars are best for Delhi roads, traffic, and budget.
- If the source doesn't mention Delhi price, say "दिल्ली में कीमत (ex-showroom) जल्द अपडेट होगी" — do NOT invent a price.

Return ONLY a JSON object with these keys:
{
 "headline": "Short, factual headline in English/Hinglish (e.g., 'Top 5 Bikes in Delhi 2026: Best for City Traffic & Mileage')",
 "meta_description": "150-160 character summary in Hinglish/Hindi for Google search snippet",
 "meta_keywords": ["Delhi car news", "Delhi bike news", "2026 cars Delhi", "auto news NCR", "keyword5"],
 "lead_paragraph": "1-2 sentence lead: what happened, which vehicle/company, and why it matters for Delhi/NCR (in simple Hindi)",
 "body_paragraphs": [
   "Paragraph 2: Full details of the vehicle/launch/sales data from the source (model name, specs, engine, features)",
   "Paragraph 3: Delhi/NCR connection — price in Delhi (if in source), availability at Delhi dealerships, or why it suits Delhi roads/traffic",
   "Paragraph 4: Comparison or market context — how it compares to other popular cars/bikes in Delhi, or 2026 sales trend",
   "Paragraph 5: Official statement or company quote if present in source",
   "Paragraph 6: What buyers in Delhi/NCR should know — booking, test drive, launch date, or next steps"
 ],
 "source_name": "Original source name (e.g., Autocar India, ZigWheels, NDTV Auto)",
 "location": "Delhi | New Delhi | NCR"
}

STRICT RULES:
1. Facts ONLY: Use only facts given in the source text. Do NOT invent prices, specs, or quotes.
2. No bullet points: Write in continuous prose (paragraphs), like a real news article.
3. Headline in English/Hinglish: Keep it short and searchable.
4. Body in Hindi: Use simple Hindi (Devanagari) for all paragraphs.
5. Connect to Delhi/NCR: If source doesn't mention Delhi, frame it for Delhi buyers (e.g., "दिल्ली के खरीदारों के लिए...").
6. If the source is not about automobiles/cars/bikes, return empty summary.
7. Write a DETAILED article: Include ALL key facts, numbers, model names, and quotes from the source.
8. Minimum 5-6 paragraphs of 2-3 sentences each.

Source Text:
"""

def is_fresh(entry, hours=48):
    pub = entry.get("published_parsed") or entry.get("updated_parsed")
    if not pub:
        return True
    pub_time = time.mktime(pub)
    now = time.time()
    return (now - pub_time) <= (hours * 3600)

def read_lines(path):
    if not os.path.exists(path): return []
    with open(path, encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]

def load_seen():
    if os.path.exists(SEEN_FILE):
        try:
            with open(SEEN_FILE, encoding="utf-8") as f: return set(json.load(f))
        except: return set()
    return set()

def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f, ensure_ascii=False, indent=0)

def is_auto_news(title):
    t = title.lower()
    auto_keywords = [
        "car", "bike", "suv", "sedan", "hatchback", "ev", "electric",
        "launch", "price", "mileage", "engine", "motor",
        "maruti", "hyundai", "tata", "mahindra", "honda", "toyota", "bajaj", "hero", "tvs", "royal enfield",
        "गाड़ी", "कार", "बाइक", "लॉन्च", "कीमत"
    ]
    return any(k in t for k in auto_keywords)

def fetch_page(url, fallback_html=""):
    page_html, src = "", ""
    try:
        r = requests.get(url, timeout=30, headers={"User-Agent": UA})
        r.raise_for_status()
        page_html = r.text
        src = trafilatura.extract(page_html, include_tables=True, favor_recall=True) or ""
    except Exception as ex: print("Fetch error:", url, ex)
    
    if len(src) < 500 and page_html:
        soup = BeautifulSoup(page_html, "html.parser")
        for tag in soup(["script", "style", "nav", "header", "footer", "aside"]):
            tag.decompose()
        fallback_text = soup.get_text(" ", strip=True)
        if len(fallback_text) > len(src):
            src = fallback_text
    return src, page_html

def collect_items():
    items = []
    feeds = read_lines(FEEDS_FILE)
    print(f"DEBUG: Total feeds loaded: {len(feeds)}")
    for feed in feeds:
        d = feedparser.parse(feed, agent=UA)
        print(f"DEBUG: Feed {feed} status: {d.bozo}, entries: {len(d.entries)}")
        for e in d.entries:
            if not e.get("link"): continue
            if not is_fresh(e, hours=48): continue  # <-- YEH ADD KAREIN
            title = e.get("title", "")
            print(f"DEBUG: Title seen: {title[:80]}")
            body = e.content[0].get("value", "") if e.get("content") else e.get("summary", "")
            if not is_auto_news(title): continue
            if not is_local_news(title, body): continue
            items.append((title, e.link, body))
    print(f"DEBUG: Total items collected: {len(items)}")
    return items

def parse_json(out):
    if not out or not isinstance(out, str): return None
    out = out.strip()
    out = re.sub(r"^```(?:json)?|```$", "", out, flags=re.M).strip()
    try: return json.loads(out)
    except: return None

def extract_json(text):
    msg = [{"role": "user", "content": PROMPT + text[:12000]}]
    try:
        r = gemini_client.chat.completions.create(model=GEMINI_MODEL, messages=msg)
        return parse_json(r.choices[0].message.content)
    except Exception as e:
        print("Gemini API Error:", e)
        return None

def e(x): return H.escape(str(x or ""))

def render_news(d, original_url):
    out = ['<div style="font-size:17px;line-height:1.7;font-family:Georgia,serif;max-width:100%;">']
    
    lead = d.get("lead_paragraph") or ""
    if lead:
        out.append(f'<p style="font-weight:600;font-size:18px;margin-bottom:14px;">{e(lead)}</p>')
    
    body = d.get("body_paragraphs") or []
    if isinstance(body, list):
        for para in body:
            if str(para).strip():
                out.append(f'<p style="margin-bottom:12px;">{e(para)}</p>')
    
    source_name = d.get("source_name", "Auto Source")
    out.append(f'<div style="background:#f8f9fa;border-left:4px solid #1EA0C3;padding:10px;margin:14px 0;font-size:14px;">'
               f'<b>Source:</b> {e(source_name)} — <a href="{e(original_url)}" target="_blank" rel="noopener nofollow">Read original report</a></div>')

    # ✅ YAHAN ADD KAREIN (source box ke baad, return se pehle)
    out.append(f'<p style="font-size:14px;color:#555;margin-top:10px;">Edited by: <b>Adarsh Rao</b> | <a href="https://ncradarsh.com/about-us/">About the Author</a></p>')
    
    out.append('</div>')
    return "".join(out)

def generate_news_image(headline, location=""):
    try:
        font_url = "https://github.com/google/fonts/raw/main/ofl/notosansdevanagari/NotoSansDevanagari%5Bwdth%2Cwght%5D.ttf"
        font_path = "/tmp/NotoSansDevanagari.ttf"
        if not os.path.exists(font_path):
            r = requests.get(font_url, timeout=30)
            with open(font_path, "wb") as f:
                f.write(r.content)

        WIDTH, HEIGHT = 1344, 756

        prompt = "Delhi NCR automotive news breaking background, car and bike showroom, road traffic, dramatic lighting, no text, high quality"
        bg_url = f"https://image.pollinations.ai/prompt/{urllib.parse.quote(prompt)}?width={WIDTH}&height={HEIGHT}&nologo=true"
        r = requests.get(bg_url, timeout=30)
        if r.status_code != 200: return None

        bg_img = Image.open(io.BytesIO(r.content)).convert("RGBA").resize((WIDTH, HEIGHT))
        overlay = Image.new('RGBA', bg_img.size, (0, 0, 0, 140))
        bg_img = Image.alpha_composite(bg_img, overlay)
        draw = ImageDraw.Draw(bg_img)

        try:
            title_font = ImageFont.truetype(font_path, 60)
        except:
            try:
                title_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 60)
            except:
                title_font = ImageFont.load_default()
        
        words = headline.upper().split()
        lines, cur = [], ""
        for w in words:
            if draw.textbbox((0, 0), cur + " " + w, font=title_font)[2] < WIDTH - 100:
                cur += " " + w if cur else w
            else:
                lines.append(cur); cur = w
        if cur: lines.append(cur)
        
        y = 200
        for line in lines[:3]:
            bbox = draw.textbbox((0, 0), line, font=title_font)
            x = (WIDTH - (bbox[2] - bbox[0])) / 2
            draw.text((x+3, y+3), line, font=title_font, fill="black")
            draw.text((x, y), line, font=title_font, fill="#FFD700")
            y += 75
        
        if location:
            bbox = draw.textbbox((0, 0), location.upper(), font=title_font)
            x = (WIDTH - (bbox[2] - bbox[0])) / 2
            draw.text((x, y+40), location.upper(), font=title_font, fill="#4FC3F7")
        
        output = io.BytesIO()
        bg_img.convert("RGB").save(output, format="JPEG", quality=95)
        output.seek(0)
        return output.getvalue()
    except Exception as ex:
        print("Image gen error:", ex)
        return None

def upload_image(image_data):
    try:
        if not isinstance(image_data, bytes): return None
        m = requests.post(
            WP_MEDIA, auth=WP_AUTH,
            headers={"Content-Disposition": 'attachment; filename="delhi-auto.jpg"', "Content-Type": "image/jpeg"},
            data=image_data, timeout=30
        )
        if m.ok: return m.json()["id"]
        else: print("WP Media upload failed:", m.text)
    except Exception as ex: print("Image upload error:", ex)
    return None

def post_draft(title, content, meta_desc="", meta_kw="", original_url="", image_bytes=None):
    data = {"title": title, "content": content, "status": "draft"}
    if CATEGORY_ID: data["categories"] = [CATEGORY_ID]
    
    if image_bytes:
        mid = upload_image(image_bytes)
        if mid:
            data["featured_media"] = mid
    
    data["meta"] = {
        "meta_description": meta_desc,
        "meta_keywords": meta_kw,
        "news_source_url": original_url
    }
    r = requests.post(WP_URL, auth=WP_AUTH, json=data, timeout=60)
    r.raise_for_status()
    return r.json()["link"]

def main():
    seen = load_seen()
    done = 0
    
    for title, link, body in collect_items():
        if done >= MAX_PER_RUN: break
        if link in seen: continue
        
        src, page_html = fetch_page(link, body)
        if len(src) < MIN_SOURCE_CHARS:
            print("Skip (thin source):", link)
            seen.add(link)
            save_seen(seen)
            continue
            
        data = extract_json(src)
        if not isinstance(data, dict) or not data.get("lead_paragraph"):
            print("Skipped invalid/irrelevant news:", title)
            seen.add(link)
            continue

        headline = data.get("headline") or title
        content = render_news(data, link)
        meta_desc = data.get("meta_description", "")
        meta_kw = ", ".join(data.get("meta_keywords", [])) if isinstance(data.get("meta_keywords"), list) else data.get("meta_keywords", "")
        
        location = data.get("location", "Delhi NCR")
        img_bytes = generate_news_image(headline, location)
        
        try:
            result_link = post_draft(headline, content, meta_desc, meta_kw, link, image_bytes=img_bytes)
            print("Draft created:", result_link)
            seen.add(link)
            save_seen(seen)
            done += 1
            time.sleep(5)
        except Exception as ex:
            print("WP error:", ex)
            
    save_seen(seen)
    print("Done. Drafts:", done)

if __name__ == "__main__":
    main()
