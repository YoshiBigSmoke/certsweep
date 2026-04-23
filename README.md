# WebExplorer

A domain discovery and reconnaissance tool that finds real websites by TLD or geographic region using public certificate transparency logs and web archive data.

## How it works

WebExplorer queries three public sources in parallel:

- **[crt.sh](https://crt.sh)** — Certificate Transparency Logs. Every HTTPS certificate issued publicly is logged here, making it an index of the internet's SSL-enabled domains.
- **[Wayback Machine CDX API](https://web.archive.org)** — Internet Archive's crawl index. Captures domains that predate mandatory HTTPS, including older or less common sites.
- **[urlscan.io](https://urlscan.io)** — Web scanning service. Additional domain coverage (optional API key for best results).

After discovery, it verifies each domain with DNS resolution and an HTTP probe, reporting live status, IP, TLS usage, HTTP status code, page title, and server header.

Results are cached locally in SQLite so repeated scans accumulate knowledge over time and work offline if sources are unavailable.

## Features

- Discovery via crt.sh + Wayback Machine + urlscan.io in parallel
- Prefix-based fallback scanning when global queries return partial results
- Patient retry logic for crt.sh (up to 4 attempts with backoff)
- Local SQLite cache — no duplicate storage, strict per-TLD isolation
- Full scan results cached: IP, HTTP status, title, server
- 60+ country TLDs organized by geographic region
- Generic and new gTLD support (.com, .io, .ai, .xyz, .tech, etc.)
- Rich terminal UI with progress bars and colored output

## Installation

```bash
git clone https://github.com/YOUR_USERNAME/webexplorer.git
cd webexplorer
pip install -r requirements.txt
```

Python 3.10+ required.

## Usage

```bash
# Single country
python3 webexplorer.py -t .co
python3 webexplorer.py -t .jp

# Multiple TLDs at once
python3 webexplorer.py -t .ke .ng .za

# Full region
python3 webexplorer.py -r latam
python3 webexplorer.py -r africa
python3 webexplorer.py -r europe

# Generic / global TLDs
python3 webexplorer.py -r generic      # .com .net .org .io .co .app .dev .ai
python3 webexplorer.py -r new-gtld     # .xyz .online .site .tech .store ...

# Control output
python3 webexplorer.py -t .au -l 50          # 50 domains per TLD (default: 30)
python3 webexplorer.py -t .au -w 20          # 20 parallel threads (default: 15)
python3 webexplorer.py -t .au -o results.txt # save live domains to file

# Cache management
python3 webexplorer.py --cache-info          # show what's stored locally
python3 webexplorer.py -t .co --no-cache     # force fresh data (still saves)
```

## Available regions

| Region | TLDs |
|--------|------|
| `africa` | .za .ng .ke .gh .tz .ug .et .sn .cm .ci .ma .dz .tn .eg |
| `asia` | .jp .kr .th .vn .id .ph .my .sg .bd .lk .np .mm |
| `latam` | .mx .br .ar .co .cl .pe .ve .ec .bo .py .uy .gt .hn .sv .ni .cr .pa .do .cu |
| `europe` | .de .fr .es .it .pt .nl .be .pl .ro .cz .sk .hu .hr .rs .bg .ua .gr |
| `middleeast` | .sa .ae .ir .iq .sy .jo .lb .il .tr .pk |
| `oceania` | .au .nz .fj .pg .sb .vu .ws .to |
| `generic` | .com .net .org .io .co .app .dev .ai |
| `new-gtld` | .xyz .online .site .tech .store .shop .cloud .digital .world .space .life .live .media .news |
| `usa` | .us .gov .edu .mil |
| `canada` | .ca |
| `uk` | .uk .co.uk .org.uk .me.uk |

## Cache

Results are stored automatically in `webexplorer/cache.db` (SQLite). Each scan adds new domains without overwriting existing entries. If crt.sh is unavailable, the tool falls back to cached data for the exact TLD requested — no cross-TLD mixing.

```bash
# Query the cache directly
sqlite3 webexplorer/cache.db "SELECT domain, ip, status, title FROM domains WHERE tld='co' AND alive=1;"
sqlite3 webexplorer/cache.db "SELECT tld, COUNT(*) FROM domains GROUP BY tld;"
```

## Data sources

All sources used are public and free:

| Source | What it provides |
|--------|-----------------|
| crt.sh | Certificate transparency logs (Sectigo) |
| Wayback Machine | Internet Archive CDX API |
| urlscan.io | Web scan index (free tier, API key optional) |

## Disclaimer

This tool queries only public data sources and does not perform any intrusive scanning. Intended for educational and research purposes.
