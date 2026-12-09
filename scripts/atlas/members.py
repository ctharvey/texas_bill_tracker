"""Build the 90R member roster: Texas Legislature Online identity joined to Legislative Reference Library history.

Identity and display names come from capitol.texas.gov (the names bill histories use). Party, district and
service history come from lrl.texas.gov records through the 89th Legislature. Members-elect with no LRL
record, or whose record is from the other chamber, take party and district from the 2026 election results file
when the ballot name agrees, and otherwise stay unknown; nothing is inferred from names or bill content.
Standard library only, so the server can run it from the deployer's bare repository.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import http.client
import http.cookiejar
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from atlas.paths import REPO_ROOT

ROOT = REPO_ROOT
OUT = ROOT / 'data' / 'members.json'
LEGISLATURE = '90'
SESSION_START_YEAR = 2027
TLO = 'https://capitol.texas.gov/Members/'
LRL = 'https://lrl.texas.gov/legeLeaders/members/'
UA = {'User-Agent': 'Mozilla/5.0 (compatible; texas-bill-atlas roster import; +https://billatlas.org)'}
SUFFIXES = {'jr', 'sr', 'ii', 'iii', 'iv'}
PARTY = {'D': 'Democratic', 'R': 'Republican'}
RETRY_STATUS = {429, 500, 502, 503, 504}
ATTEMPTS, BACKOFF = 4, (5, 20, 60)  # seconds slept before attempts 2, 3 and 4
# Minimum seconds between requests to a host. At 1 s the LRL answered 429 within a run's ~42 requests (2026-12-09).
HOST_DELAY = {'lrl.texas.gov': 5.0}
LINK = re.compile(r"MemberInfo\.aspx\?Leg=(\d+)&(?:amp;)?Chamber=([HS])&(?:amp;)?Code=(\w+)'>\s*([^<]+?)\s*</a>")


class Fetcher:
    def __init__(self, delay: float = 1.0):
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.delay, self.last = delay, 0.0

    def __call__(self, url: str, data: dict | None = None) -> str:
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        gap = max(self.delay, HOST_DELAY.get(urllib.parse.urlsplit(url).hostname or '', 0.0))
        for attempt in range(ATTEMPTS):
            wait = self.last + gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                with self.opener.open(urllib.request.Request(url, data=body, headers=UA), timeout=60) as response:
                    return response.read().decode('utf-8', 'replace')
            except urllib.error.HTTPError as exc:
                # A 503 from the LRL ended a whole roster run on 2026-12-06; 4xx other than 429 is a real answer.
                if exc.code not in RETRY_STATUS or attempt == ATTEMPTS - 1:
                    raise
                exc.close()
            except (OSError, http.client.HTTPException):
                # Dropped or reset connections surface from read() as these, not as URLError.
                if attempt == ATTEMPTS - 1:
                    raise
            finally:
                self.last = time.monotonic()
            time.sleep(BACKOFF[attempt])


def tokens(name: str) -> list[str]:
    plain = unicodedata.normalize('NFKD', name or '').encode('ascii', 'ignore').decode().lower()
    plain = re.sub(r'"[^"]*"', ' ', plain)
    return [t for t in re.sub(r"[^a-z' ]", ' ', plain.replace('-', ' ')).replace("'", '').split()
            if t not in SUFFIXES and len(t) > 1]


def nickname(name: str) -> str | None:
    found = re.search(r'"([^"]+)"', name or '')
    return tokens(found.group(1))[0] if found and tokens(found.group(1)) else None


def same_person(full_name: str, display_name: str, lrl_name: str) -> bool:
    """Surname must equal the TLO display surname; the given name must agree (nickname or prefix allowed)."""
    surname = tokens(display_name.split(',')[0])
    theirs = tokens(lrl_name)
    if not surname or theirs[-len(surname):] != surname or len(theirs) <= len(surname):
        return False
    mine = tokens(full_name)
    given = {g for g in (mine[0] if mine else None, nickname(full_name)) if g}
    if ',' in display_name:
        given |= set(tokens(display_name.split(',', 1)[1])[:1])
    other = theirs[0]
    return any(g == other or (min(len(g), len(other)) >= 3 and (g.startswith(other) or other.startswith(g))) for g in given)


def tlo_roster(fetch: Fetcher) -> list[dict]:
    members = []
    for chamber in 'HS':
        url = f'{TLO}Members.aspx?Chamber={chamber}'
        page = fetch(url)
        form = dict(re.findall(r'name="(__[A-Z]+)" id="__[A-Z]+" value="([^"]*)"', page))
        page = fetch(url, {**form, 'ddlLegislature': LEGISLATURE, 'btnGo': 'Go'})
        rows = [(code, html.unescape(name).strip()) for leg, ch, code, name in LINK.findall(page) if leg == LEGISLATURE]
        if not rows:
            raise RuntimeError(f'No {LEGISLATURE}th Legislature members listed for chamber {chamber}')
        for code, display in rows:
            info = fetch(f'{TLO}MemberInfo.aspx?Leg={LEGISLATURE}&Chamber={chamber}&Code={code}')
            title = re.search(r'<h1>Information for (Rep\.|Sen\.|Lt\. Gov\.)\s*(.*?)</h1>', info, re.S)
            members.append({'chamber': 'house' if chamber == 'H' else 'senate', 'code': code, 'display_name': display,
                            'full_name': html.unescape(title.group(2)).strip() if title else None,
                            'role': {'Rep.': 'representative', 'Sen.': 'senator', 'Lt. Gov.': 'lieutenant_governor'}
                            .get(title.group(1)) if title else None})
    return members


def cells(cell: str) -> list[str]:
    return [re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', part))).strip()
            for part in re.split(r'<br\s*/?>', cell) if re.sub(r'<[^>]+>|\s', '', part)]


def lrl_rows(page: str) -> list[dict]:
    found = []
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S)[1:]:
        # The link text, not the img alt: a quoted nickname ("Chuy") ends the alt attribute early.
        anchor = re.search(r'<a [^>]*memberID=(\d+)[^>]*>(.*?)</a>', row, re.S)
        member_id = re.search(r'memberID=(\d+)', row)
        full = ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', anchor.group(2))).split()) if anchor else ''
        tds = re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)
        if not (full and member_id and len(tds) >= 8):
            continue
        district, chambers, years, sessions, parties = (cells(c) for c in tds[1:6])
        # LRL can list fewer districts than stints (one district for a House-then-Senate career), so align on
        # chambers and only attach a district when the counts agree.
        at = lambda values, i: values[i] if len(values) == len(chambers) else None
        stints = [{'chamber': {'H': 'house', 'S': 'senate'}.get(c, c), 'district': at(district, i),
                   'years': at(years, i) or '', 'legislatures': at(sessions, i), 'party': at(parties, i)}
                  for i, c in enumerate(chambers)]
        if len(district) == 1 and stints:
            stints[0]['district'] = district[0]  # A single listed district is the current one.
        found.append({'lrl_id': member_id.group(1), 'name': full, 'stints': stints})
    return found


def service_years(stints: list[dict]) -> int | None:
    total, seen = 0, False
    for stint in stints:
        span = re.fullmatch(r'(\d{4})\s*-\s*(\d{4})', stint['years'])
        if span:
            seen = True
            total += max(0, min(int(span.group(2)), SESSION_START_YEAR) - int(span.group(1)))
    return total if seen else None


def load_elect(path: Path | None) -> dict:
    if not path or not path.exists():
        return {}
    data = json.loads(path.read_text('utf-8'))
    if data.get('format') != 'texas-bill-members-elect-v1':
        raise RuntimeError(f'Unrecognized members-elect file: {path}')
    return data


def elect_lookup(member: dict, key: str, elect: dict, roster_keys: frozenset | set = frozenset()) -> dict | None:
    """The members-elect entry for a roster member: the exact "<chamber>|<display name>" key, else the one same-chamber
    entry whose surname tokens equal (or trail) the member's and whose ballot name is the same person. Accents, suffixes
    and compound surnames spell differently between TLO and the election file ("Ibáñez" / "Ibanez"). An entry whose key
    belongs to another roster member is never borrowed."""
    entries = elect.get('members') or {}
    if key in entries:
        return entries[key]
    chamber = key.split('|', 1)[0]
    mine = tokens(member['display_name'].split(',')[0])
    if not mine:
        return None
    found = []
    for other, won in entries.items():
        if other in roster_keys or other.split('|', 1)[0] != chamber:
            continue
        theirs = tokens(other.split('|', 1)[1].split(',')[0])
        if not theirs or not (mine[-len(theirs):] == theirs or theirs[-len(mine):] == mine):
            continue
        if same_person(member['full_name'], member['display_name'], won.get('ballot_name', '')):
            found.append(won)
    return found[0] if len(found) == 1 else None


def elect_entry(member: dict, key: str, record: dict | None, same_chamber: bool, elect: dict,
                roster_keys: frozenset | set = frozenset()) -> dict | None:
    """The 2026 election result for a member LRL cannot place in this chamber: no record at all, or a record from
    the other chamber (a representative elected to the Senate). Used only when the ballot name agrees."""
    if record is not None and same_chamber:
        return None
    won = elect_lookup(member, key, elect, roster_keys)
    if not won:
        return None
    if not same_person(member['full_name'], member['display_name'], won.get('ballot_name', '')):
        print('Members-elect entry ignored, ballot name disagrees:', key, won.get('ballot_name'))
        return None
    return won


def lrl_list(fetch: Fetcher, leg: str, chamber: str, tolerate_missing: bool) -> list[dict]:
    url = LRL + 'membersearch.cfm?' + urllib.parse.urlencode({'leg': leg, 'chamber': chamber})
    try:
        return lrl_rows(fetch(url))
    except urllib.error.HTTPError as exc:
        # The LRL may not list the current legislature yet; a retryable error exhausted by Fetcher still raises.
        if not tolerate_missing or exc.code in RETRY_STATUS:
            raise
        print(f'LRL has no {leg}th Legislature {chamber} list yet (HTTP {exc.code})')
        return []


SUFFIX_END = re.compile(r',?\s+(Jr\.?|Sr\.?|II|III|IV)\s*$')


def suffix_aliases(roster: dict) -> dict:
    """Bills list "Ochoa, Jr." where TLO's display name is "Ochoa": map "<chamber>|<surname>, <suffix>" to the member
    key for members whose full name ends in a generational suffix. Never shadows a real key."""
    aliases = {}
    for key, member in roster.items():
        found = SUFFIX_END.search(member.get('full_name') or '')
        if not found:
            continue
        alias = f"{member['chamber']}|{member['display_name'].split(',')[0].strip()}, {found.group(1)}"
        if alias != key and alias not in roster:
            aliases[alias] = key
    return aliases


def build(fetch: Fetcher, elect: dict | None = None) -> dict:
    elect = elect or {}
    members = tlo_roster(fetch)
    pool = {}
    previous = str(int(LEGISLATURE) - 1)
    for leg in (previous, LEGISLATURE):
        for chamber in 'HS':
            for row in lrl_list(fetch, leg, chamber, tolerate_missing=leg == LEGISLATURE):
                pool[row['lrl_id']] = row
    roster_keys = {f"{m['chamber']}|{m['display_name']}" for m in members}

    def resolve(member: dict, candidates: list[dict]) -> dict | None:
        exact = [r for r in candidates if tokens(r['name']) == tokens(member['full_name'])]
        hits = exact or [r for r in candidates if same_person(member['full_name'], member['display_name'], r['name'])]
        return hits[0] if len(hits) == 1 else None

    roster, unresolved = {}, []
    for member in members:
        if member['role'] == 'lieutenant_governor' or not member['full_name']:
            continue
        record = resolve(member, list(pool.values()))
        key = f"{member['chamber']}|{member['display_name']}"
        if record is None:
            # A members-elect entry (ballot name agreeing) means a new member LRL cannot have: skip the search.
            listed = elect_lookup(member, key, elect, roster_keys)
            if not (listed and same_person(member['full_name'], member['display_name'], listed.get('ballot_name', ''))):
                surname = member['display_name'].split(',')[0]
                history = lrl_rows(fetch(LRL + 'membersearch.cfm?' + urllib.parse.urlencode({'last': surname})))
                record = resolve(member, history)
        latest = record['stints'][0] if record and record['stints'] else None
        same_chamber = bool(latest and latest['chamber'] == member['chamber'])
        party = PARTY.get(latest['party'], latest['party']) if latest and latest['party'] else None
        source = 'Texas Legislative Reference Library, latest recorded service' if party else None
        basis = 'service' if party else None
        district = latest['district'] if same_chamber else None
        won = elect_entry(member, key, record, same_chamber, elect, roster_keys)
        if won:
            district = won.get('district')
            if not party or (won.get('party') and won['party'] != party):
                party, source, basis = won.get('party'), won.get('source') or elect.get('source'), 'election'
        roster[key] = {
            **{k: member[k] for k in ('chamber', 'code', 'display_name', 'full_name')},
            'party': party,
            'party_source': source,
            'party_basis': basis,
            'district': district,
            'election_margin_pct': won.get('margin_pct') if won else None,
            'service': record['stints'] if record else [],
            'first_year': min((int(s['years'][:4]) for s in record['stints'] if s['years'][:4].isdigit()), default=None) if record else None,
            'years_served': service_years(record['stints']) if record else None,
            'new_to_chamber': not same_chamber,
            'lrl_id': record['lrl_id'] if record else None,
            'links': {'tlo': f"{TLO}MemberInfo.aspx?Leg={LEGISLATURE}&Chamber={member['chamber'][0].upper()}&Code={member['code']}",
                      **({'lrl': f"{LRL}memberDisplay.cfm?memberID={record['lrl_id']}"} if record else {})},
        }
        if record is None:
            unresolved.append(member['display_name'])
    aliases = suffix_aliases(roster)
    counts = {c: sum(1 for m in roster.values() if m['chamber'] == c) for c in ('house', 'senate')}
    if counts['house'] < 140 or counts['senate'] < 25:
        raise RuntimeError(f'Roster looks incomplete: {counts}')
    return {'format': 'texas-bill-members-v1', 'session': '90R',
            'generated_at': dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00', 'Z'),
            'sources': [TLO + 'Members.aspx', LRL + 'lrlhome.cfm'] + ([elect['source_url']] if elect.get('source_url') else []),
            'counts': counts, 'without_service_record': sorted(unresolved),
            'without_party': sorted(m['display_name'] for m in roster.values() if not m['party']),
            'members': dict(sorted(roster.items())), 'aliases': dict(sorted(aliases.items()))}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=OUT)
    parser.add_argument('--elect', type=Path, default=ROOT / 'data' / 'members_elect_2026.json',
                        help='Election results for members-elect without an LRL record (optional)')
    args = parser.parse_args()
    roster = build(Fetcher(), load_elect(args.elect))
    temp = args.out.with_suffix('.json.tmp')
    temp.write_text(json.dumps(roster, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    os.replace(temp, args.out)
    print(json.dumps({'counts': roster['counts'], 'without_service_record': len(roster['without_service_record']),
                      'without_party': roster['without_party']}))
    return 0
