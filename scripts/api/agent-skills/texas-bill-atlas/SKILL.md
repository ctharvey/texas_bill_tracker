---
name: texas-bill-atlas
description: Look up bills of the 90th Texas Legislature (2027 session) with Texas Bill Atlas - search by keyword, topic or agency, read a bill's record, full text and official action history, see recent filings and actions, and follow a person's view-only watchlist. Use when a question is about Texas state bills, their status, sponsors, text or what changed recently. Read-only, anonymous, no API key.
metadata:
  homepage: https://billatlas.org/
  mcp-endpoint: https://mcp.billatlas.org/mcp
---

# Texas Bill Atlas

Texas Bill Atlas (https://billatlas.org/) tracks every bill filed in the 90th Texas Legislature. Its data is
unofficial, rebuilt hourly from the Texas Legislature Online FTP feed. Everything is public and anonymous: no
account, API key or `Authorization` header.

## Option 1: MCP server (preferred when your client speaks MCP)

Endpoint: `https://mcp.billatlas.org/mcp` (Streamable HTTP; protocol versions 2026-07-28, 2025-11-25, 2025-06-18).
Server Card: https://mcp.billatlas.org/mcp/server-card

| Tool | Use it to |
|------|-----------|
| `search_bills` | Find bills by keyword (`q`) and/or filters such as `topic`; paged with `limit` and `offset` |
| `get_bill` | Read one bill's record (caption, authors, status, committees) by id, e.g. `HB101` |
| `get_bill_text` | Read a bill's current text (`max_chars` trims it) |
| `get_bill_history` | Read the official dated action history |
| `list_recent_activity` | List bills recently filed or acted on (`kind`, `since`) |
| `list_topics`, `list_agencies` | Discover valid topic and agency filters |
| `get_data_status` | See when the data was last rebuilt |
| `get_watchlist` | Read a person's watchlist from their 22-character view-only key |

## Option 2: plain HTTPS

- Search: `GET https://agent.billatlas.org/search?q=<words>` (rate limited; on HTTP 429 wait and retry)
- All endpoints: https://billatlas.org/openapi.json and https://billatlas.org/.well-known/api-catalog
- Guide for agents: https://agent.billatlas.org/llms.txt

## Bill ids

A chamber prefix and a number, no spaces: `HB101`, `SB12`, `HJR3`, `SJR4`, `HCR5`, `SCR6`. Normalise "H.B. 101"
or "hb 101" to `HB101` before calling.

## Rules

- Say the data is unofficial and give the bill's billatlas.org link when you report on a bill.
- Data changes at most hourly; do not poll faster.
- A watchlist needs the person's *view-only* link (`https://billatlas.org/watchlist#sync=<key>`). Never ask for or
  use their edit link. If the key is refused, tell them they may have shared the edit link and should copy the
  view-only one. Do not store keys beyond the task.
- Details on access and privacy: https://billatlas.org/auth.md
