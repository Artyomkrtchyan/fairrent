"""Collect long-term apartment rentals and photo galleries through CloakBrowser."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .parser import parse_listing_html
from .probe_listam import checked_record, is_long_term_rental
from .scraper import ListingPipeline, looks_blocked


SOURCE = 'https://www.list.am/category/56'


def catalogue_links(html, url):
    """Read actual navigation links; discard tracking parameters and outside hosts."""
    soup = BeautifulSoup(html, 'html.parser')
    container = soup.select_one('#contentr')
    if container is None:
        raise ValueError('Catalogue container is missing; blocked or changed markup')
    urls = []
    for anchor in container.select('a[href]'):
        parsed = urlparse(urljoin(url, anchor['href']))
        if parsed.scheme == 'https' and parsed.netloc == 'www.list.am' and re.fullmatch(r'/item/\d+', parsed.path):
            clean = 'https://www.list.am' + parsed.path
            if clean not in urls:
                urls.append(clean)
    next_url = None
    for anchor in soup.select('a[href]'):
        if 'Հաջորդը' not in anchor.get_text(' ', strip=True):
            continue
        parsed = urlparse(urljoin(url, anchor['href']))
        if parsed.scheme != 'https' or parsed.netloc != 'www.list.am' or not re.fullmatch(r'/category/56/\d+', parsed.path):
            raise ValueError('Unexpected next-page link; refusing to leave rental catalogue')
        next_url = 'https://www.list.am' + parsed.path
        break
    if not urls:
        raise ValueError('Catalogue contains no item links; refusing an empty snapshot')
    return urls, next_url


def read_page(page, url, delay, interactive=False):
    if delay:
        time.sleep(delay)
    response = page.goto(url, wait_until='domcontentloaded', timeout=45000)
    html = page.content()
    if response is None or response.status >= 400 or looks_blocked(html):
        status = response.status if response else 'no response'
        if not interactive or not (status == 403 or looks_blocked(html)):
            raise ValueError(f'Access blocked or failed ({status}) at {url}; '
                             'run with --interactive to complete browser verification manually')
        print(f'\n[MANUAL ACTION] Access check at {url}.\n'
              'Complete any verification yourself in the opened Edge window.\n'
              'Wait until the actual catalogue/listing appears, then return here.\n'
              'If verification cannot be completed, press Ctrl+C to stop.', flush=True)
        input('Press Enter ONLY after the actual page is visible: ')
        # Do not reuse the original challenge response status after a manual navigation.
        current = urlparse(page.url)
        expected = urlparse(url)
        if current.scheme != expected.scheme or current.netloc != expected.netloc or current.path != expected.path:
            raise ValueError('Browser is not on the requested page; refusing to parse another page')
        html = page.content()
        if looks_blocked(html):
            raise ValueError('Verification is still blocking the page; previous snapshot preserved')
    # Wait for the actual catalogue or item, not background map/ad requests.
    page.locator('#contentr' if '/category/' in url else 'h1[itemprop="name"]').first.wait_for(state="attached", timeout=15000)
    return page.content()


def collect_browser(page, *, pages=1, start_page=1, max_listings=3, delay=2, interactive=False):
    pipeline = ListingPipeline(delay=0)
    records, visited_items, visited_pages = [], set(), set()
    current = SOURCE if start_page == 1 else f'{SOURCE}/{start_page}'
    complete = False
    try:
        for _ in range(pages):
            if current in visited_pages:
                raise ValueError('Pagination loop detected')
            visited_pages.add(current)
            links, next_url = catalogue_links(read_page(page, current, delay, interactive), current)
            for url in links:
                if url in visited_items:
                    continue
                if len(visited_items) >= max_listings:
                    return records, False
                visited_items.add(url)
                html = read_page(page, url, delay, interactive)
                parsed = parse_listing_html(html, url.rsplit('/', 1)[1])
                if not is_long_term_rental(parsed):
                    continue
                records.append(checked_record(html, url, pipeline))
                print(f'[COLLECTED] {url}', flush=True)
            if next_url is None:
                complete = True
                break
            current = next_url
        return records, complete
    finally:
        pipeline.close()


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n')
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    page_limit = parser.add_mutually_exclusive_group()
    page_limit.add_argument('--pages', type=int, help='Number of catalogue pages to visit')
    page_limit.add_argument('--end-page', type=int, help='Last catalogue page to visit (inclusive)')
    parser.add_argument('--start-page', type=int, default=1)
    parser.add_argument('--max-listings', type=int, default=3, help='Maximum detail pages to request')
    parser.add_argument('--delay', type=float, default=2)
    parser.add_argument('--headless', action='store_true', help='Use only after testing unattended access')
    parser.add_argument('--interactive', action='store_true',
                        help='Keep the browser open at access checks so you can complete verification manually')
    parser.add_argument('--output', default='data/raw/listam-rentals.json')
    args = parser.parse_args()
    if args.start_page < 1 or (args.end_page is not None and args.end_page < args.start_page):
        parser.error('start-page must be positive and end-page must be at least start-page')
    pages = args.pages if args.pages is not None else 1
    if args.end_page is not None:
        pages = args.end_page - args.start_page + 1
    if pages < 1 or args.max_listings < 1 or not 0 <= args.delay < float('inf'):
        parser.error('pages/max-listings must be positive and delay finite/nonnegative')
    if args.interactive and args.headless:
        parser.error('--interactive requires a visible browser; omit --headless')
    if args.interactive and not sys.stdin.isatty():
        parser.error('--interactive requires an interactive terminal')
    report_path = str(Path(args.output).with_suffix('.run.json'))
    started = datetime.now(timezone.utc).isoformat()
    try:
        from cloakbrowser import launch
        browser = launch(headless=args.headless)
        try:
            records, complete = collect_browser(browser.new_page(), pages=pages, start_page=args.start_page,
                                                max_listings=args.max_listings, delay=args.delay,
                                                interactive=args.interactive)
        finally:
            browser.close()
        if not records:
            raise ValueError('No eligible rental apartments; previous snapshot preserved')
        complete = complete and args.start_page == 1
        # Keep immutable successful snapshots so price changes can be compared later.
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        snapshot = Path(args.output).parent / 'history' / f'listam-{stamp}.json'
        write_json(snapshot, records)
        write_json(args.output, records)
        write_json(report_path, {'status': 'success', 'started_at': started, 'source_url': SOURCE,
                                'count': len(records), 'complete': complete, 'snapshot': str(snapshot)})
        print(f'Exported {len(records)} rentals to {args.output}; complete={complete}')
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        write_json(report_path, {'status': 'failed', 'started_at': started, 'source_url': SOURCE,
                                'complete': False, 'error': str(exc) or type(exc).__name__})
        print(f'Collection failed: {str(exc) or type(exc).__name__}\nPrevious listings snapshot was preserved.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
