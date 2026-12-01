#!/usr/bin/env python3
"""Import 90R bill-history XML from Texas's expressly provided bulk FTP service.

No scraping of capitol.texas.gov. No dependencies beyond Python's standard library.
If the published format differs from the fields we can parse, this script exits
without overwriting the last good snapshot. Run from the repository root.
"""

from __future__ import annotations

import argparse
import datetime as dt
import ftplib
import hashlib
from html.parser import HTMLParser
import io
import itertools
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import time
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
from atlas.common import bill_order
from atlas.paths import SCRIPTS_DIR
from atlas.sync.ftp import BILL_RE, FOLDERS, HOST, ROOT, XML_SIZE_LIMIT, enumerate_xml, ftp_bytes, ftp_names  # noqa: F401
from atlas.sync.files import _atomic_write, _load_json, _write_if_changed  # noqa: F401
from atlas.sync.parse import (
    COMPANION, DOCUMENT_DOCTYPES, DOCUMENT_PATHS, ENACTED_PHRASES, HEARD_PHRASES, PASSED_PHRASES, SCHEDULED_PHRASES,
    SUBJECT_CODE, TEXT_FILE_RE, TEXT_URL_PATH, _vote_count, all_text, current_committee, first_text, hearing_stage,
    infer_status, local_tag, member_names, normalize_date, parse_bill_number, parse_bill_xml, parse_committees,
    parse_companions, parse_documents, parse_events, parse_subjects, parse_text_versions, text_url_path
)  # noqa: F401
from atlas.sync.texts import (
    BILL_DIR_RE, CODE_RE, PLACEHOLDER_RECHECK_S, SOURCE_BACKFILL_PER_RUN, TEXT_INDEX_FORMAT, TEXT_PENDING_FORMAT,
    TEXT_RECHECK_RUNS, TextNotPosted, _BLANK, _HEADING, _LEAD_FORMAT, _LEAD_INDENT, _LineParser, _MDTM_STAMP,
    _PLACEHOLDER, _TAGS, _age_s, _decode_html, _escape, _load_index, _normalize, _render, _source_modified,
    bill_text_markdown, plain_paragraphs, sync_texts, text_recheck_due
)  # noqa: F401
from atlas.sync.history import HISTORY_FORMAT, pop_history, sync_history  # noqa: F401
from atlas.sync.documents import (
    DOCUMENTS_FORMAT, DOCUMENT_LABELS, WITNESSES_FORMAT, _ProseParser, _document_url_path, _mdtm, _prose_blocks,
    document_markdown, sync_documents
)  # noqa: F401
from atlas.sync.witnesses import (
    WITNESS_HEARING_CODES, WITNESS_ROOT, _WIT_BILL, _WIT_DATE, _WIT_ENTRY, _WIT_POSITION, parse_witness_list,
    sync_witnesses, witness_list_path
)  # noqa: F401
from atlas.sync.snapshot import (
    CONNECTION_ERRORS, HEARTBEAT, INCOMPLETE_SHARE, ListingFormatError, MAX_RECONNECTS, PARSER_VERSION, RECHECK_RUNS,
    STATE_FORMAT, STATUS_FORMAT, STATUS_NAME, _LIST_DOS, _LIST_UNIX, _fingerprint, _list_entries, _synchronize,
    choose_generated_at, commit_state, connect, list_xml, load_state, load_stored_histories, plan_fetches,
    synchronize, write_status
)  # noqa: F401


OUT = Path(__file__).resolve().parents[1] / "data" / "bills.json"


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=OUT)
    parser.add_argument('--max-files',type=int,default=25000)
    parser.add_argument('--text-dir',type=Path,default=None)
    parser.add_argument('--max-texts',type=int,default=400)
    parser.add_argument('--history-dir',type=Path,default=None)
    parser.add_argument('--documents-dir',type=Path,default=None)
    parser.add_argument('--max-docs',type=int,default=200)
    parser.add_argument('--failures-file',type=Path,default=None,
                        help='Write the secondary stages that failed here, one per line (the unit fails on a non-empty file '
                             'after building feeds); the snapshot itself is still written')
    parser.add_argument('--state',type=Path,default=None,
                        help='Fingerprints of the history files already read (default: ftp-history-state.json next to --out)')
    parser.add_argument('--max-histories',type=int,default=3000,help='Most history files read per run; the rest wait')
    parser.add_argument('--history-minutes',type=float,default=20,
                        help='Stop starting history reads after this many minutes; the rest wait for the next run')
    parser.add_argument('--full',action='store_true',help='Read every history file, ignoring fingerprints, caps and time limit')
    args=parser.parse_args()
    failures=[]
    prior=json.loads(args.out.read_text(encoding='utf-8')) if args.out.exists() else {'bills':[]}
    state_path=args.state or args.out.with_name('ftp-history-state.json')
    state={'paths':{}} if args.full else load_state(state_path)
    history_dir=args.history_dir or args.out.parent/'history'
    with ftplib.FTP(HOST,timeout=55) as conn:
        conn.login('anonymous','legislative-research@example.invalid')
        histories={}
        snapshot,stats=synchronize(conn,prior,args.max_files,histories,state,
                                   None if args.full else args.max_histories,
                                   None if args.full else time.monotonic()+args.history_minutes*60,
                                   connect)
    temp=args.out.with_suffix('.json.tmp')
    temp.write_text(json.dumps(snapshot,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    os.replace(temp,args.out)
    print(json.dumps(stats,indent=2))
    if stats.get('incomplete'):
        failures.append(f"incomplete read: {stats['transfer_errors']} of {stats.get('fetched', stats['listed'])} transfers failed")
    history_ok=False
    try:
        load_stored_histories(snapshot['bills'],histories,history_dir)
        history_counts=sync_history(histories,history_dir)
        print(json.dumps({'history':history_counts},indent=2))
        history_ok=not history_counts.get('failed')
    except Exception as exc:  # History files are secondary; never fail a written snapshot.
        print(f"HISTORY SYNC FAILED, snapshot unaffected: {exc}",file=sys.stderr)
        failures.append(f"history: {exc}")
    # Order: snapshot, then history, then state. A file counts as read only once both hold what it produced;
    # otherwise its old entry stays and the next run reads it again.
    if not history_ok:
        state.pop('pending',None)
    try:
        commit_state(state,state_path)
    except OSError as exc:  # Without state the next run reads more files; nothing published is wrong.
        print(f"STATE WRITE FAILED, next run re-reads: {exc}",file=sys.stderr)
        failures.append(f"state: {exc}")
    try:
        with ftplib.FTP(HOST,timeout=55) as conn:
            conn.login('anonymous','legislative-research@example.invalid')
            text_counts=sync_texts(conn,snapshot['bills'],args.text_dir or args.out.parent/'text',args.max_texts,
                                   args.out.with_name('ftp-text-pending.json'))
        print(json.dumps({'texts':text_counts},indent=2))
    except Exception as exc:  # Text files are secondary; never fail a written snapshot.
        print(f"TEXT SYNC FAILED, snapshot unaffected: {exc}",file=sys.stderr)
        failures.append(f"texts: {exc}")
    try:
        documents_dir=args.documents_dir or args.out.parent/'history'
        with ftplib.FTP(HOST,timeout=55) as conn:
            conn.login('anonymous','legislative-research@example.invalid')
            document_counts=sync_documents(conn,histories,documents_dir,args.max_docs)
            print(json.dumps({'documents':document_counts},indent=2))
            witness_counts=sync_witnesses(conn,histories,documents_dir,args.max_docs)
            print(json.dumps({'witnesses':witness_counts},indent=2))
    except Exception as exc:  # Documents and witness lists are secondary; never fail a written snapshot.
        print(f"DOCUMENT SYNC FAILED, snapshot unaffected: {exc}",file=sys.stderr)
        failures.append(f"documents: {exc}")
    try:
        write_status(args.out.with_name(STATUS_NAME),snapshot,stats,failures)
    except OSError as exc:  # daily_check.py then reports the last run as old; the data itself is published.
        print(f"STATUS WRITE FAILED: {exc}",file=sys.stderr)
        failures.append(f"status: {exc}")
    if args.failures_file is not None:
        args.failures_file.write_text(''.join(f"{line}\n" for line in failures),encoding='utf-8')
    return 0


if __name__=='__main__':
    try:
        sys.exit(main())
    except (*ftplib.all_errors, RuntimeError, OSError, ValueError) as exc:
        print(f"SYNC FAILED, previous snapshot preserved: {exc}",file=sys.stderr)
        sys.exit(1)
