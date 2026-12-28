# NCR Vehicle News Bot (Delhi & NCR)

Automated local news fetcher, AI rewriter, and WordPress draft publisher for **Times of NCR** covering Delhi NCR, Faridabad, and nearby NCR regions.

## Features

- Fetches local news from RSS feeds and official sources (Delhi, NCR, Haryana NCR).
- Filters relevant news using location keywords.
- Rewrites articles in simple Hindi/English mix using Gemini AI (without copying original content).
- Automatically adds source attribution and original link.
- Generates Meta Description & Keywords for SEO.
- Creates WordPress drafts with custom NewsArticle schema ready.
- Runs automatically 3 times a day via GitHub Actions (6:00 AM, 12:00 PM, 5:30 PM IST).

## Tech Stack

- Python 3.11
- feedparser, BeautifulSoup, trafilatura
- OpenAI SDK (Gemini API compatible)
- WordPress REST API
- GitHub Actions (Cron Schedule)

## Repository Structure

```text
ncr-haryana-bot/
├── .github/
│   └── workflows/
│       └── haryana-news.yml
├── feeds.txt
├── requirements.txt
├── rewrite_feed.py
└── README.md
