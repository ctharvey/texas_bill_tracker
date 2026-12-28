"""Per-bill share cards: chip labels, card model/version, cards.json, rendered.json and share page images."""
import datetime as dt
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from atlas.feeds import share as feeds_share
from atlas.feeds import site as feeds_site

BILL = {'id': 'HB5', 'caption': 'Relating to   water\n rights.', 'chamber': 'House', 'status': 'Filed',
        'filed_at': '2026-11-09', 'authors': ['Smith', 'Jones', 'Lee'], 'last_action_date': '2027-02-10',
        'subjects': ['Family--Juvenile Delinquency', 'Water--General', 'Taxes--Sales', 'Roads--Tolls']}


def meta(html, name):
    return re.search(rf'<meta (?:property|name)="{re.escape(name)}" content="([^"]*)">', html).group(1)


def test_subject_labels_use_the_specific_tail():
    assert feeds_share.subject_labels(['Family--Juvenile Delinquency']) == ['Juvenile Delinquency']


def test_subject_labels_generic_tails_use_the_head():
    assert feeds_share.subject_labels(['City Government--General']) == ['City Government']
    assert feeds_share.subject_labels(['Education--Primary & Secondary--Other School Personnel']) == ['Education']


def test_subject_labels_repeated_tails_use_heads():
    got = feeds_share.subject_labels(['City Government--Employees/Officers', 'County Government--Employees/Officers'])
    assert got == ['City Government', 'County Government']


def test_subject_labels_title_case_dedupe_and_skip_junk():
    assert feeds_share.subject_labels(['LIEUTENANT GOVERNOR']) == ['Lieutenant Governor']
    assert feeds_share.subject_labels(['Taxes--General', 'Taxes--General', None, 5, '   ', 'Roads--Tolls']) == ['Taxes', 'Tolls']


def test_card_model_fields():
    m = feeds_share.card_model(BILL)
    assert m['number'] == 'HB 5'
    assert m['byline'] == 'Filed Nov 9, 2026 · By Smith and 2 others'
    assert m['caption'] == 'Relating to water rights.'
    assert len(m['subjects']) == 3
    assert '90th Legislature' in m['session']
    assert m['chamber'] == 'House' and m['status'] == 'Filed'


def test_card_model_author_string_and_single_author():
    piped = feeds_share.card_model({'id': 'SB2', 'filed_at': '2026-11-09', 'author': 'Smith | Jones | Lee'})
    assert piped['byline'] == 'Filed Nov 9, 2026 · By Smith'  # lead author only; no author list to count
    one = feeds_share.card_model({'id': 'SB2', 'filed_at': '2026-11-09', 'authors': ['Smith']})
    assert one['byline'] == 'Filed Nov 9, 2026 · By Smith'
    assert 'other' not in one['byline']
    two = feeds_share.card_model({'id': 'SB2', 'authors': ['Smith', 'Jones']})
    assert two['byline'] == 'By Smith and 1 other'


def test_card_model_missing_filed_at_drops_filed_part():
    m = feeds_share.card_model({'id': 'SB2', 'authors': ['Smith']})
    assert m['byline'] == 'By Smith'
    assert 'Filed' not in m['byline']


def test_card_version_is_stable_and_tracks_changes():
    m = feeds_share.card_model(BILL)
    v = feeds_share.card_version(m)
    assert v == feeds_share.card_version(dict(m))
    assert re.fullmatch(r'[0-9a-f]{12}', v)
    assert feeds_share.card_version({**m, 'status': 'Passed'}) != v


def test_write_og_cards(tmp_path):
    out = tmp_path / 'og'
    snap = {'bills': [BILL, {'id': '../evil', 'caption': 'x'}, {'id': 'HB0'}, {'id': 'SB9', 'caption': 'c'}]}
    assert feeds_share.write_og_cards(snap, out) == (2, True)
    data = json.loads((out / 'cards.json').read_text('utf-8'))
    assert data['format'] == 'texas-bill-og-cards-v1'
    assert set(data['bills']) == {'HB5', 'SB9'}
    assert data['bills']['HB5']['v'] == feeds_share.card_version(feeds_share.card_model(BILL))
    assert data['bills']['HB5']['active'] == '2027-02-10'
    assert data['bills']['SB9']['active'] == ''
    assert feeds_share.write_og_cards(snap, out) == (2, False)


def test_write_og_cards_empty_snapshot_leaves_existing_file(tmp_path):
    out = tmp_path / 'og'
    out.mkdir()
    (out / 'cards.json').write_text('keep me', 'utf-8')
    assert feeds_share.write_og_cards({'bills': []}, out) == (0, False)
    assert feeds_share.write_og_cards({'bills': [{'id': 'bad'}]}, out) == (0, False)
    assert (out / 'cards.json').read_text('utf-8') == 'keep me'


def test_load_rendered(tmp_path):
    p = tmp_path / 'rendered.json'
    p.write_text(json.dumps({'format': 'texas-bill-og-rendered-v1', 'bills': {
        'HB5': 'abc123', '../x': 'abc123', 'HB0': 'abc123', 'SB1': 'NOTHEX', 'SB2': 7}}), 'utf-8')
    assert feeds_share.load_rendered(p) == {'HB5': 'abc123'}


def test_load_rendered_unreadable_gives_empty(tmp_path):
    wrong = tmp_path / 'wrong.json'
    wrong.write_text(json.dumps({'format': 'other', 'bills': {'HB5': 'abc123'}}), 'utf-8')
    bad = tmp_path / 'bad.json'
    bad.write_text('{not json', 'utf-8')
    assert feeds_share.load_rendered(wrong) == {}
    assert feeds_share.load_rendered(tmp_path / 'missing.json') == {}
    assert feeds_share.load_rendered(bad) == {}


def test_share_page_without_image_uses_site_card():
    html = feeds_share.share_page(BILL)
    assert meta(html, 'og:image') == 'https://billatlas.org/social-card.png'
    assert meta(html, 'og:image:alt') == 'Texas Bill Atlas'


def test_share_page_with_image_version_uses_bill_card():
    html = feeds_share.share_page(BILL, image_v='abc123')
    want = 'https://billatlas.org/live/og/HB5.png?v=abc123'
    assert meta(html, 'og:image') == want
    assert meta(html, 'twitter:image') == want
    assert meta(html, 'og:image:alt').startswith('HB 5: ')


def test_share_page_gives_x_the_same_image_alt_as_open_graph():
    with_card = feeds_share.share_page(BILL, image_v='abc123')
    assert meta(with_card, 'twitter:image:alt') == meta(with_card, 'og:image:alt')
    assert meta(with_card, 'twitter:image:alt').startswith('HB 5: Relating to water rights.')
    assert meta(feeds_share.share_page(BILL), 'twitter:image:alt') == 'Texas Bill Atlas'


def test_write_share_pages_uses_rendered_versions(tmp_path):
    snap = {'bills': [BILL, {'id': 'SB9', 'caption': 'Other'}]}
    feeds_share.write_share_pages(snap, tmp_path, rendered={'HB5': 'abc123'})
    hb5 = (tmp_path / 'HB5.html').read_text('utf-8')
    sb9 = (tmp_path / 'SB9.html').read_text('utf-8')
    assert meta(hb5, 'og:image') == 'https://billatlas.org/live/og/HB5.png?v=abc123'
    assert meta(sb9, 'og:image') == 'https://billatlas.org/social-card.png'

def test_art_version_hashes_the_file_and_ignores_missing_or_bad_ids(tmp_path):
    (tmp_path / 'HB486.jpg').write_bytes(b'one')
    v = feeds_share.art_version('HB486', tmp_path)
    assert re.fullmatch(r'[0-9a-f]{12}', v)
    (tmp_path / 'HB486.jpg').write_bytes(b'two')
    assert feeds_share.art_version('HB486', tmp_path) != v
    assert feeds_share.art_version('HB487', tmp_path) is None
    assert feeds_share.art_version('../HB486', tmp_path) is None


def test_card_model_adds_art_only_when_the_bill_has_a_file(tmp_path):
    plain = feeds_share.card_model(BILL, tmp_path)
    assert 'art' not in plain
    assert feeds_share.card_version(plain) == feeds_share.card_version(feeds_share.card_model(BILL, tmp_path / 'missing'))
    (tmp_path / 'HB5.jpg').write_bytes(b'art')
    with_art = feeds_share.card_model(BILL, tmp_path)
    assert with_art['art'] == feeds_share.art_version('HB5', tmp_path)
    assert feeds_share.card_version(with_art) != feeds_share.card_version(plain)


def test_repo_art_files_are_named_for_bills_and_small():
    for path in feeds_share.OG_ART_DIR.glob('*'):
        assert path.suffix == '.jpg' and feeds_site.BILL_ID.fullmatch(path.stem), path.name
        assert path.stat().st_size <= 2_000_000, path.name  # build_og.mjs refuses larger files


def test_share_page_og_url_carries_the_card_version_and_canonical_stays_plain():
    page = feeds_share.share_page({'id': 'HB486', 'caption': 'c'}, image_v='52c122380bfa')
    assert meta(page, 'og:url') == 'https://billatlas.org/bill/HB486?c=52c122380bfa'
    assert '<link rel="canonical" href="https://billatlas.org/bill/HB486">' in page
    plain = feeds_share.share_page({'id': 'HB486', 'caption': 'c'})
    assert meta(plain, 'og:url') == 'https://billatlas.org/bill/HB486'


def jsonld(html):
    # The page's one Legislation block (SEO chunk 6 adds a BreadcrumbList block beside it).
    found = [json.loads(t) for t in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)]
    assert [d['@type'] for d in found] == ['Legislation', 'BreadcrumbList']
    return found[0]


def test_share_page_carries_schema_org_legislation_from_the_official_record_only():
    bill = {**BILL, 'id': 'HJR3', 'filed_at': '2026-11-09', 'last_action_date': '2026-11-12', 'authors': ['Luther', ' '],
            'subjects': ['Animals', 'State Symbols'],
            'text_versions': [{'code': 'I', 'name': 'Introduced', 'html': 'ftp://x/HJ00003I.HTM'}, {'code': '../x', 'name': 'Bad'}]}
    data = jsonld(feeds_share.share_page(bill, headline='An AI line that must not appear'))
    assert data['@type'] == 'Legislation' and data['legislationIdentifier'] == 'HJR 3'
    assert data['legislationType'] == 'Joint resolution'
    assert data['description'] == 'Relating to water rights.'
    assert (data['dateCreated'], data['dateModified']) == ('2026-11-09', '2026-11-12')
    assert data['author'] == [{'@type': 'Person', 'name': 'Luther'}]
    assert data['keywords'] == ['Animals', 'State Symbols']
    assert data['sameAs'] == data['isBasedOn'] == 'https://capitol.texas.gov/BillLookup/History.aspx?LegSess=90R&Bill=HJR3'
    assert data['url'] == 'https://billatlas.org/bill/HJR3'
    assert data['workExample']['contentUrl'] == 'https://billatlas.org/live/text/HJR3/I.md'
    assert data['workExample']['legislationLegalValue'] == 'https://schema.org/UnofficialLegalValue'
    assert 'AI line' not in json.dumps(data)


def test_legal_force_is_stated_only_for_enacted_bills_with_a_recorded_effective_date():
    # #41, on the final record of six real 89R bills. HB 2 became law, but its record gives no single day.
    real = json.loads((ROOT / 'tests/fixtures/89R-bills.json').read_text('utf-8'))
    force = {k: feeds_share.legal_force(b, dt.date(2025, 7, 1)) for k, b in real.items()}
    assert force == {'HB1001': None, 'HB1232': None, 'HB2': None, 'HB2516': 'InForce', 'HJR2': None, 'SB3': None}
    law = {**BILL, 'status': 'Enacted', 'actions': ['Signed by the Governor', 'Effective on 9/1/27'], 'last_action': '06/20/2027 E Effective on 9/1/27'}
    assert feeds_share.legal_force(law, dt.date(2027, 8, 31)) == 'NotInForce'
    assert feeds_share.legal_force(law, dt.date(2027, 9, 1)) == 'InForce'
    assert feeds_share.legal_force({**law, 'last_action': '07/01/2027 H Remarks'}, dt.date(2027, 8, 31)) == 'NotInForce'
    for changed in ({'status': 'Vetoed'}, {'status': 'Passed'}, {'actions': [], 'last_action': '06/20/2027 E Effective on 13/1/27'}, {'actions': None, 'last_action': None}):
        assert feeds_share.legal_force({**law, **changed}, dt.date(2027, 9, 2)) is None
    assert feeds_share.legislation_jsonld(law, today=dt.date(2027, 9, 1))['legislationLegalForce'] == 'https://schema.org/InForce'
    assert 'legislationLegalForce' not in jsonld(feeds_share.share_page(BILL))


def test_share_page_jsonld_cannot_be_closed_by_a_caption_and_skips_missing_fields():
    html = feeds_share.share_page({'id': 'SB9', 'caption': 'Relating to </script><script>alert(1)</script> things.'})
    data = jsonld(html)
    assert data['description'] == 'Relating to </script><script>alert(1)</script> things.'
    assert '</script><script>alert' not in html.split('application/ld+json">', 1)[1].split('</script>', 1)[0]
    assert not {'dateCreated', 'dateModified', 'author', 'keywords', 'workExample'} & set(data)
