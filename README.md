# Instagram Public Profile Analyzer

A Python command-line tool that collects **publicly available** information from Instagram profiles: bio text, public business contact fields, link-in-bio contacts, and basic account statistics. Built as a learning project for OSINT practice.

## What it does

- Takes usernames, `@handles`, or profile URLs
- Fetches public profile data through the Apify Instagram Profile Scraper
- Extracts public emails and phone numbers from bios, business fields, and link-in-bio pages
- Calculates average likes, comments, and engagement rate
- Extracts hashtags and mentions from bios
- Exports results to CSV and/or JSON
- Logs activity to `scraper.log`

## What it does NOT do

- It does not find hidden or private emails or phone numbers
- It does not access private accounts
- It does not bypass any login or security feature

## Responsible use

Use this tool only on accounts you own or have permission to analyze. Collecting personal data may be regulated by privacy laws (such as GDPR), and automated scraping may violate Instagram's Terms of Service. The script requires the `--confirm-authorized` flag and limits runs to 25 profiles by default.

## Installation

```bash
git clone https://github.com/asamullahesafzai/insta-info-tool.git
cd insta-info-tool
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Setup

Get a free API token from [Apify](https://apify.com) and set it:

```bash
export APIFY_TOKEN="your_token_here"
```

Or put it in a `.env` file (already ignored by git):

```
APIFY_TOKEN=your_token_here
```

> **Prefer `APIFY_TOKEN` over `--token`.** The `--token` flag is kept for backward
> compatibility, but command-line arguments can be visible in process lists
> (`ps aux`, `/proc`) and shell history. If both are set, the environment
> variable wins.

## Usage

```bash
# Single or multiple usernames
python3 scraper.py username1 username2 --confirm-authorized

# From a file (one username per line)
python3 scraper.py -f usernames.txt --confirm-authorized

# Crawl link-in-bio pages and export both formats
python3 scraper.py username1 --crawl-links --format both --confirm-authorized
```

### Options

| Option | Description |
|---|---|
| `-f`, `--file` | Text file with one username per line |
| `-o`, `--out` | Output file name prefix |
| `--format` | `csv`, `json`, or `both` |
| `--crawl-links` | Look for public contacts on the link-in-bio page |
| `--max-profiles` | Max profiles per run (default 25) |
| `--delay` | Seconds between link crawls (default 2) |
| `--token` | Apify token fallback (not recommended; `APIFY_TOKEN` env/`.env` is preferred) |
| `--confirm-authorized` | Required. Confirms you have permission |
| `-v`, `--verbose` | Detailed logging |

## Output

Each record includes: username, full name, verified/private/business status, category, followers, following, posts, average likes and comments, engagement rate, external URL, public emails and phones, hashtags, mentions, bio, and collection time.

## Notes

- Scraper field names may change. If a column comes out empty, run with `--format json` and check the actual field names.
- The link crawler respects `robots.txt` and blocks private or local network addresses.

## Author

Asamullah ([@asamullahesafzai](https://github.com/asamullahesafzai))
