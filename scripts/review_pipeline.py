#!/usr/bin/env python3
"""Private, budgeted Luna classification and targeted review; never publishes results."""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import ftplib
import hashlib
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time
import traceback
import unicodedata
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from urllib.request import Request, urlopen

from atlas.extraction import classify_bill as classification
from atlas.extraction import extract_bill as detailed
import law_context
import contextlib
from atlas.llm.extraction_cache import (
    AlreadyBilled, ApiStopped, BudgetExceeded, CacheBusy, CacheCoolingDown, CapacityUnavailable, LongContext,
    NotSubmitted, OutcomeUnresolved, ResponseCache, UnresolvedCall, atomic_json, canonical_hash,
)
from atlas.common import plain_paragraphs

# The code is in atlas/review/. A patch on this module does not reach a lookup there: patch the name in the
# module that looks it up.
from atlas.review.files import RUN_TROUBLE, _read_json, utc_stamp  # noqa: F401
from atlas.review.documents import MarkdownOnly, download_document, load_markdown_document, version_listed  # noqa: F401
from atlas.review.outcomes import (
    ACCOUNT_BACKOFF_S, ACCOUNT_PROBLEMS, ACCOUNT_STOP, ACCOUNT_UNKNOWN, NOT_SUBMITTED_STEPS, PER_BILL_ERRORS,
    PER_BILL_NOT_SUBMITTED, SAFE_CODE, STOP_REQUESTED, UNRESOLVED_STEP, WorkerStopped, account_code, account_error,
    account_problem, account_summary, check_limits, held_note, held_outcome, next_step, request_stop, stop_worker,
    stops_run, unresolved_keys
)  # noqa: F401
from atlas.review.questions import (
    CODE_IDS, CONDITIONS, OBLIGATION, QUESTIONS_LATER, StatuteText, claim_at, questions_for, resolution_request,
    resolve, run_document, spend_marker, statutory_sources
)  # noqa: F401
from atlas.review.rebinding import (
    body_hash, own_number_pattern, rebind_dependent_records, rebind_equivalent_reviews, reuse_companion_review
)  # noqa: F401
from atlas.review.publish.agencies import (
    AGENCY_NAME_ALIASES, AGENCY_NAME_DEFINITIONS, _CODE_HEADER, _GENERIC_AGENCY, _definitions_cache, _name_table,
    _name_tables, agency_id_for, agency_name_definitions, agency_name_key, generic_agency_id, named_agency_id,
    public_agencies
)  # noqa: F401
from atlas.review.publish.tags import (
    TAG_FIELDS, TAG_SHARDS, live_reviews, public_entry, publish_shards, publish_tags, review_time, same_but_stamp,
    served_markdown, served_text_dir
)  # noqa: F401
from atlas.review.publish.highlights import (
    HIGHLIGHT_KINDS, KEY_EFFECTS, _PDF_ARTIFACT, _alnum_stream, highlight_entry, locate_quote, publish_highlights
)  # noqa: F401
from atlas.review.publish.changes import _current_reviews, _publish_dir, publish_changes, publish_fiscal  # noqa: F401
from atlas.review.publish.status import publish_status, try_publish_status  # noqa: F401
from atlas.review.publish.luna import RELATED_EMBEDDER, publish_luna, publish_related  # noqa: F401
from atlas.review.queue import (
    CAPACITY_PAUSE, DOWNLOAD_ERRORS, OUTAGE_LIMIT, PARKED_STAGES, PARK_RETRY_S, QUIET_ROTATION, answered,
    attach_law_context, first_pass_attempt, first_pass_retry_reason, note_first_pass, queue_candidates, quiet_bills,
    quiet_group, record_failure, reuse_law_context, review_rank, review_text_hash, verified_claims
)  # noqa: F401
from atlas.review.slots import (
    LATER_PROGRESS, RefusedBills, _key_fn, _second_pass, _show_in_flight, _slot_pass, flex_crash_allowance,
    later_slots, set_later_progress, single_job_units
)  # noqa: F401
from atlas.review.second_pass import (
    SCOPE_SHARE, audit_jobs, audit_reviews, due_bills, entity_jobs, scan_entities, scope_votes, suggest_topics,
    topic_jobs
)  # noqa: F401
from atlas.review.worker import (
    CodeUpdate, IDLE_MARKER, IDLE_MAX_S, IDLE_POLL_S, ROOT, _REAL_SLEEP, _stat_entries, build_parser, git_head,
    inputs_signature, main, output_signature, publish_after_stop, settle_idle_marker, wait_while_idle
)  # noqa: F401


if __name__ == "__main__":
    main()
