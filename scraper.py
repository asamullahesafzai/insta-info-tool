#!/usr/bin/env python3
"""
Instagram Public Profile Analyzer
---------------------------------
Sirf PUBLIC data collect karta hai: bio, public business contact fields,
link-in-bio page par likhe hue public contacts, aur basic stats.
Private / hidden email ya phone nahi nikalta (aur nikal bhi nahi sakta).

Usage examples:
  python3 scraper.py user1 user2 --confirm-authorized
  python3 scraper.py -f usernames.txt --crawl-links --format both --confirm-authorized
"""

import argparse
import csv
import ipaddress
import json
import logging
import os
import re
import socket
import sys
import time
from datetime import datetime
from urllib import robotparser
from urllib.parse import urljoin, urlparse

import requests

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
PHONE_RE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
USERNAME_RE = re.compile(r"^[a-z0-9._]{1,30}$")
HASHTAG_RE = re.compile(r"#(\w+)")
MENTION_RE = re.compile(r"@([A-Za-z0-9._]+)")
JUNK_EMAIL_SUFFIX = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")
USER_AGENT = "Mozilla/5.0 (compatible; PublicProfileAnalyzer/1.0)"
MAX_PAGE_BYTES = 500_000
CHUNK_SIZE = 8192

log = logging.getLogger("insta-tool")


# ---------------------------------------------------------------- helpers
def load_dotenv(path=".env"):
    """Chota sa .env loader (extra library ki zaroorat nahi)."""
    if not os.path.isfile(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    except OSError as exc:
        log.warning(".env read fail (%s): %s", path, exc)


def normalize_username(raw):
    """@name, URL ya plain name ko clean username bana deta hai."""
    raw = raw.strip()
    if not raw:
        return None
    if "instagram.com" in raw:
        if "//" not in raw:
            raw = "https://" + raw
        parts = [p for p in urlparse(raw).path.split("/") if p]
        raw = parts[0] if parts else ""
    name = raw.lstrip("@").lower()
    return name if USERNAME_RE.match(name) else None


def clean_emails(emails):
    out = []
    for e in emails:
        e = e.strip().lower().rstrip(".")
        if e.endswith(JUNK_EMAIL_SUFFIX) or e in out:
            continue
        out.append(e)
    return out


def clean_phones(phones):
    out = []
    for p in phones:
        p = p.strip()
        digits = re.sub(r"\D", "", p)
        if 8 <= len(digits) <= 15 and p not in out:
            out.append(p)
    return out


def extract_contacts(text):
    if not text:
        return [], []
    return clean_emails(EMAIL_RE.findall(text)), clean_phones(PHONE_RE.findall(text))


def first(item, *keys, default=None):
    """Scraper ke alag alag field names me se pehla jo mile wo le leta hai."""
    for k in keys:
        v = item.get(k)
        if v not in (None, ""):
            return v
    return default


# ------------------------------------------------- safe link-in-bio crawler
def is_public_host(hostname):
    """SSRF se bachne ke liye: localhost / private IP wali sites block."""
    try:
        for info in socket.getaddrinfo(hostname, None):
            ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_reserved
                or ip.is_multicast
                or ip.is_unspecified
            ):
                return False
        return True
    except (socket.gaierror, ValueError):
        return False


def allowed_by_robots(session, url):
    """robots.txt check; network errors par permissive default (True)."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        return False

    resp = None
    try:
        resp = session.get(f"{p.scheme}://{p.netloc}/robots.txt", timeout=8)
        if resp.status_code != 200:
            return True
        rp = robotparser.RobotFileParser()
        rp.parse(resp.text.splitlines())
        return rp.can_fetch(USER_AGENT, url)
    except (requests.RequestException, OSError) as exc:
        log.warning("robots.txt fetch fail (%s): %s", url, exc)
        return True
    finally:
        if resp is not None:
            resp.close()


def safe_get(session, url, max_redirects=3):
    """SSRF-safe fetch: manual redirect checks, size cap, clean socket cleanup.

    Returns the page body as bytes, ya None agar URL block ho ya fetch fail ho.
    """
    for _ in range(max_redirects + 1):
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            log.warning("Blocked unsupported URL: %s", url)
            return None
        if not is_public_host(p.hostname):
            log.warning("Blocked non-public host: %s", p.hostname)
            return None

        try:
            resp = session.get(url, timeout=10, allow_redirects=False, stream=True)
        except (requests.RequestException, OSError) as exc:
            log.warning("Request failed (%s): %s", url, exc)
            return None

        if resp.is_redirect and resp.headers.get("Location"):
            url = urljoin(url, resp.headers["Location"])
            resp.close()
            continue

        try:
            length = resp.headers.get("Content-Length", "")
            if length.isdigit() and int(length) > MAX_PAGE_BYTES:
                log.warning("Response too large (%s bytes): %s", length, url)
                return None

            chunks = []
            total = 0
            for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_PAGE_BYTES:
                    log.warning("Response exceeded %d bytes: %s", MAX_PAGE_BYTES, url)
                    return None
                chunks.append(chunk)
            return b"".join(chunks)
        except (requests.RequestException, OSError) as exc:
            log.warning("Stream read failed (%s): %s", url, exc)
            return None
        finally:
            resp.close()

    log.warning("Too many redirects, gave up: %s", url)
    return None


def crawl_link(session, url):
    """Link-in-bio page se public email/phone nikalta hai."""
    from bs4 import BeautifulSoup

    try:
        if not allowed_by_robots(session, url):
            log.info("robots.txt ne mana kiya: %s", url)
            return [], []

        content = safe_get(session, url)
        if not content:
            return [], []

        soup = BeautifulSoup(content, "html.parser")
    except (requests.RequestException, OSError) as exc:
        log.warning("Link crawl fail (%s): %s", url, exc)
        return [], []

    emails, phones = [], []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.lower().startswith("mailto:"):
            emails.append(href[7:].split("?")[0])
        elif href.lower().startswith("tel:"):
            phones.append(href[4:])
    t_emails, t_phones = extract_contacts(soup.get_text(" ", strip=True))
    return clean_emails(emails + t_emails), clean_phones(phones + t_phones)


# --------------------------------------------------------------- fetching
def fetch_profiles(usernames, token, retries=3):
    from apify_client import ApifyClient

    client = ApifyClient(token)
    for attempt in range(1, retries + 1):
        try:
            run = client.actor("apify/instagram-profile-scraper").call(
                run_input={"usernames": usernames}
            )
            # apify-client <2 returns a dict; >=2 returns a model object.
            if isinstance(run, dict):
                dataset_id = run.get("defaultDatasetId")
            else:
                dataset_id = getattr(run, "default_dataset_id", None)
            if not dataset_id:
                raise RuntimeError("Apify run me defaultDatasetId nahi mila")
            return list(client.dataset(dataset_id).iterate_items())
        except Exception as exc:
            wait = 5 * attempt
            log.warning("Attempt %d/%d fail: %s (retry %ds)", attempt, retries, exc, wait)
            if attempt == retries:
                raise
            time.sleep(wait)


def analyze(item, crawl, session, delay):
    bio = first(item, "biography", "bio", default="") or ""
    followers = first(item, "followersCount", "followers", default=0) or 0
    emails, phones = extract_contacts(bio)

    pub_email = first(item, "businessEmail", "publicEmail", "email")
    pub_phone = first(item, "businessPhoneNumber", "publicPhoneNumber", "phone")
    if pub_email:
        emails = clean_emails([pub_email] + emails)
    if pub_phone:
        phones = clean_phones([pub_phone] + phones)

    ext_url = first(item, "externalUrl", "website")
    link_sources = []
    if crawl and ext_url:
        try:
            time.sleep(delay)
            l_emails, l_phones = crawl_link(session, ext_url)
            if l_emails or l_phones:
                link_sources.append(ext_url)
            emails = clean_emails(emails + l_emails)
            phones = clean_phones(phones + l_phones)
        except Exception as exc:
            log.warning("Link crawl fail (%s): %s", ext_url, exc)

    posts = item.get("latestPosts") or []
    likes = [p.get("likesCount", 0) or 0 for p in posts if isinstance(p, dict)]
    comments = [p.get("commentsCount", 0) or 0 for p in posts if isinstance(p, dict)]
    avg_likes = round(sum(likes) / len(likes), 1) if likes else None
    avg_comments = round(sum(comments) / len(comments), 1) if comments else None
    engagement = None
    if followers and avg_likes is not None:
        engagement = round((avg_likes + (avg_comments or 0)) / followers * 100, 2)

    return {
        "username": item.get("username"),
        "full_name": first(item, "fullName", "full_name"),
        "verified": bool(item.get("verified")),
        "private": bool(first(item, "private", "isPrivate", default=False)),
        "is_business": bool(first(item, "isBusinessAccount", "isBusiness", default=False)),
        "category": first(item, "businessCategoryName", "category"),
        "followers": followers,
        "following": first(item, "followsCount", "followingCount"),
        "posts": first(item, "postsCount", "mediaCount"),
        "avg_likes": avg_likes,
        "avg_comments": avg_comments,
        "engagement_rate_pct": engagement,
        "external_url": ext_url,
        "public_emails": "; ".join(emails),
        "public_phones": "; ".join(phones),
        "contact_found_on_link": "; ".join(link_sources),
        "hashtags_in_bio": "; ".join(sorted(set(HASHTAG_RE.findall(bio)))),
        "mentions_in_bio": "; ".join(sorted(set(MENTION_RE.findall(bio)))),
        "bio": bio.replace("\n", " "),
        "collected_at": datetime.now().isoformat(timespec="seconds"),
    }


# ----------------------------------------------------------------- output
def save_csv(rows, path):
    if not rows:
        log.warning("CSV skip: koi row nahi (%s)", path)
        return False

    fieldnames = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)

    try:
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames, restval="")
            w.writeheader()
            w.writerows(rows)
        return True
    except (OSError, ValueError) as exc:
        log.error("CSV write fail (%s): %s", path, exc)
        return False


def save_json(rows, path):
    if not rows:
        log.warning("JSON skip: koi row nahi (%s)", path)
        return False

    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)
        return True
    except (OSError, ValueError) as exc:
        log.error("JSON write fail (%s): %s", path, exc)
        return False


def print_summary(rows):
    n = len(rows)
    with_email = sum(1 for r in rows if r["public_emails"])
    with_phone = sum(1 for r in rows if r["public_phones"])
    print("\n===== Summary =====")
    print(f"Profiles processed : {n}")
    print(f"Public email found : {with_email}")
    print(f"Public phone found : {with_phone}")
    for r in sorted(rows, key=lambda x: x["followers"] or 0, reverse=True)[:5]:
        print(f"  @{r['username']:<20} followers={r['followers']}  "
              f"engagement={r['engagement_rate_pct']}%")


# ------------------------------------------------------------------- main
def parse_args():
    ap = argparse.ArgumentParser(description="Instagram public profile analyzer")
    ap.add_argument("usernames", nargs="*", help="usernames, @names ya profile URLs")
    ap.add_argument("-f", "--file", help="text file jisme har line par ek username ho")
    ap.add_argument("-o", "--out", default="instagram_report", help="output file ka naam (bina extension)")
    ap.add_argument("--format", choices=["csv", "json", "both"], default="csv")
    ap.add_argument("--crawl-links", action="store_true", help="link-in-bio page se public contact dhoondo")
    ap.add_argument("--max-profiles", type=int, default=25, help="ek run me max profiles (default 25)")
    ap.add_argument("--delay", type=float, default=2.0, help="link crawl ke beech delay (seconds)")
    ap.add_argument("--token",
                    help="Apify token. NOT recommended: process list/shell history me "
                         "visible ho sakta hai. APIFY_TOKEN env ya .env prefer karein.")
    ap.add_argument("--confirm-authorized", action="store_true",
                    help="confirm karo ke aap apne ya ijazat wale accounts analyze kar rahe hain")
    ap.add_argument("-v", "--verbose", action="store_true")
    return ap.parse_args()


def main():
    args = parse_args()

    handlers = [logging.StreamHandler()]
    try:
        handlers.insert(0, logging.FileHandler("scraper.log", encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"Warning: scraper.log open nahi ho saka: {exc}", file=sys.stderr)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=handlers,
    )

    if not args.confirm_authorized:
        sys.exit("Ruk jayein: --confirm-authorized lagayein. Sirf apne ya ijazat wale "
                 "(authorized) accounts analyze karein.")

    load_dotenv()

    # Credential priority: environment/.env pehle, --token sirf fallback.
    token = os.getenv("APIFY_TOKEN")
    if not token and args.token:
        token = args.token
        log.warning("--token CLI par visible ho sakta hai; APIFY_TOKEN env/.env prefer karein.")
    if not token:
        sys.exit("APIFY_TOKEN set nahi hai. export APIFY_TOKEN=... ya .env file use karein.")

    raw = list(args.usernames)
    if args.file:
        try:
            with open(args.file, encoding="utf-8") as f:
                raw += [line for line in f
                        if line.strip() and not line.startswith("#")]
        except (OSError, ValueError) as exc:
            log.error("File read fail (%s): %s", args.file, exc)

    names, seen = [], set()
    for r in raw:
        n = normalize_username(r)
        if not n:
            log.warning("Invalid username skip: %r", r)
        elif n not in seen:
            seen.add(n)
            names.append(n)
    if not names:
        sys.exit("Koi valid username nahi mila.")
    if len(names) > args.max_profiles:
        log.warning("%d profiles me se sirf pehle %d chalenge (--max-profiles)",
                    len(names), args.max_profiles)
        names = names[: args.max_profiles]

    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT

    log.info("Fetching %d profile(s)...", len(names))
    items = fetch_profiles(names, token)

    rows = []
    for item in items:
        row = analyze(item, args.crawl_links, session, args.delay)
        if row["private"]:
            log.info("@%s private hai, sirf basic info rakhi.", row["username"])
        rows.append(row)

    if not rows:
        sys.exit("Koi result nahi aaya.")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = f"{args.out}_{stamp}"
    if args.format in ("csv", "both"):
        if save_csv(rows, base + ".csv"):
            log.info("Saved %s.csv", base)
    if args.format in ("json", "both"):
        if save_json(rows, base + ".json"):
            log.info("Saved %s.json", base)
    print_summary(rows)


if __name__ == "__main__":
    main()
