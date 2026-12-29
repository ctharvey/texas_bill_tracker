#!/usr/bin/env python3
"""Import 90R bill-history XML from Texas's expressly provided bulk FTP service.

No scraping of capitol.texas.gov pages; the only requests there are its four public RSS feeds of
upcoming meetings and floor calendars, once each per run. No dependencies beyond Python's standard
library. If the published format differs from the fields we can parse, this script exits without
overwriting the last good snapshot. Run from the repository root.
"""

from __future__ import annotations

import argparse
import ftplib
import json
import os
from pathlib import Path
import sys
import time

from atlas.sync.ftp import HOST
from atlas.sync.texts import sync_texts
from atlas.sync.history import sync_history
from atlas.sync.documents import sync_documents
from atlas.sync.witnesses import sync_witnesses
from atlas.sync.snapshot import (
    STATUS_NAME, commit_state, connect, load_state, load_stored_histories, synchronize, write_status
)
from atlas.sync.schedule import sync_schedule
from atlas.sync.recordings import sync_recordings
from atlas.sync import transcripts
from atlas.sync.transcripts import CAPTIONS_DIR, publish_transcripts, published_vids
from atlas.sync.app_snapshot import APP_NAME, write_app_snapshot
from atlas.sync.snapshot import PARSER_VERSION  # noqa: F401  # read as sync_ftp.PARSER_VERSION (test_sync_parser_version)


OUT = Path(__file__).resolve().parents[1] / "data" / "bills.json"


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=OUT)
    parser.add_argument('--today',type=Path,default=None,
                        help='where to write the hearing schedule (default: today.json next to --out when that '
                             'folder is named live; otherwise the stage is skipped)')
    parser.add_argument('--max-files',type=int,default=25000)
    parser.add_argument('--text-dir',type=Path,default=None)
    parser.add_argument('--max-texts',type=int,default=400)
    parser.add_argument('--history-dir',type=Path,default=None)
    parser.add_argument('--documents-dir',type=Path,default=None)
    parser.add_argument('--max-docs',type=int,default=200)
    parser.add_argument('--captions-dir',type=Path,default=CAPTIONS_DIR,
                        help='private caption worker folder holding one finished transcript per video')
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
    app_path=args.out.with_name(APP_NAME)
    try:  # Never leave an older app snapshot beside a newer bills.json if this run is killed here.
        app_path.unlink(missing_ok=True)
    except OSError:  # The write below replaces it, or the failure path deletes it again.
        pass
    os.replace(temp,args.out)
    try:
        write_app_snapshot(app_path,snapshot,args.out)
    except Exception as exc:  # The full snapshot is published; the app falls back to bills.json.
        print(f"BILLS-APP WRITE FAILED, app falls back to bills.json: {exc}",file=sys.stderr)
        try:
            app_path.unlink(missing_ok=True)
        except OSError:
            pass
        failures.append(f"bills-app: {exc}")
    print(json.dumps(stats,indent=2))
    if stats.get('incomplete'):
        failures.append(f"incomplete read: {stats['transfer_errors']} of {stats.get('fetched', stats['listed'])} transfers failed")
    history_ok=False
    histories_loaded=False
    try:
        load_stored_histories(snapshot['bills'],histories,history_dir)
        histories_loaded=True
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
    # Order: the schedule reads the published bills and the stored histories, so it runs after both.
    today_path=args.today or (args.out.parent/'today.json' if args.out.absolute().parent.name=='live' else None)
    if today_path is not None:
        if not histories_loaded:
            failures.append("schedule: skipped, stored histories not loaded")
            print("schedule: skipped, stored histories not loaded",file=sys.stderr)
        else:
            try:  # Recording links are secondary; never fail a written snapshot.
                recordings_counts=sync_recordings(today_path.parent/'hearings'/'90R.json')
                print(json.dumps({'recordings':recordings_counts},indent=2))
                if recordings_counts['stale']:
                    failures.append("recordings: the Senate archive has not answered for a day")
            except Exception as exc:  # Recording links are secondary; never fail a written snapshot.
                print(f"recordings: {exc}",file=sys.stderr)
                failures.append(f"recordings: {exc}")
        if histories_loaded or transcripts.PUBLIC:
            transcript_vids=set()
            try:  # Transcript pages are secondary; never fail a written snapshot.
                links={}
                if transcripts.PUBLIC:
                    links['public']=True
                    if histories_loaded:
                        links.update(bills=snapshot['bills'],histories=histories)
                transcript_counts=publish_transcripts(today_path.parent/'hearings'/'90R.json',args.captions_dir,
                                                      today_path.parent/'transcripts',**links)
                print(json.dumps({'transcripts':{name:value for name,value in transcript_counts.items()
                                                 if name!='vids'}},indent=2))
                if transcript_counts['invalid']:
                    failures.append(f"transcripts: {transcript_counts['invalid']} invalid")
                transcript_vids=set(transcript_counts.get('vids') or ())
            except Exception as exc:  # The published index still says what is online.
                print(f"transcripts: {exc}",file=sys.stderr)
                failures.append(f"transcripts: {exc}")
                transcript_vids=published_vids(today_path.parent/'transcripts')
        if histories_loaded:
            # Passed only when something is published: otherwise the call is exactly what it was before.
            transcript_arg={'transcripts':transcript_vids} if transcript_vids else {}
            try:  # The hearing schedule is secondary; never fail a written snapshot.
                schedule_counts=sync_schedule(snapshot['bills'],histories,today_path,
                                              today_path.parent/'hearings'/'90R.json',
                                              **transcript_arg)
                print(json.dumps({'schedule':{
                    'hearings':len(schedule_counts['hearings']),'meetings':len(schedule_counts['meetings']),
                    'calendars':len(schedule_counts['calendars']),'placements':len(schedule_counts['placements']),
                    'failed':schedule_counts['failed'],'stale_feeds':schedule_counts['stale_feeds']}},indent=2))
                for name in schedule_counts['stale_feeds']:
                    failures.append(f"schedule: {name} has not answered for a day")
            except Exception as exc:  # The hearing schedule is secondary; never fail a written snapshot.
                print(f"SCHEDULE SYNC FAILED, snapshot unaffected: {exc}",file=sys.stderr)
                failures.append(f"schedule: {exc}")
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
