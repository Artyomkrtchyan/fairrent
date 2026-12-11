"""Bounded List.am JSON export without database writes or synthetic fallbacks."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlparse

from .parser import parse_listing_html
from .geography import DISTRICTS
from .scraper import ListingPipeline, looks_blocked


FIELDS = (
    "external_id", "title", "price", "currency", "period", "lat", "lon",
    "area_sqm", "rooms_count", "floor", "total_floors", "district", "url",
    "utilities_included", "coordinate_source", "coordinate_confidence", "district_source", "images",
)


def is_long_term_rental(item):
    return item.get("transaction_type") == "rent" and item.get("period") == "month"


def checked_record(html, url, pipeline):
    if looks_blocked(html):
        raise ValueError("Source returned a challenge or access-denied page")
    external_id = re.fullmatch(r"/item/(\d+)/?", urlparse(url).path)
    if not external_id:
        raise ValueError("Expected a List.am item URL")
    parsed = parse_listing_html(html, external_id.group(1))
    parsed.update(id=external_id.group(1), url=url)
    if not is_long_term_rental(parsed):
        raise ValueError("Not a verified long-term rental; sales and unknown categories are excluded")
    checked = pipeline.parse_and_validate_record(parsed)
    if checked is None or not checked.get("title"):
        raise ValueError("Listing did not pass validation; inspect the source markup")
    checked["period"] = parsed["period"]
    checked["images"] = parsed["images"]
    # Explicit Armenian locative district mention; keep this provenance separate
    # from the shared parser's structured district fields.
    if not checked.get("district"):
        mentions = {aliases[0] for aliases in DISTRICTS.values()
                    for alias in aliases if re.search(r'[\u0531-\u0587]', alias)
                    and re.search(r'(?<!\w)' + re.escape(alias) + r'ում(?!\w)',
                                  checked["title"], re.I)}
        if len(mentions) == 1:
            checked["district"] = mentions.pop()
            checked["district_source"] = "list.am:title-mention"
    return {field: checked.get(field) for field in FIELDS}


def export(args):
    parsed_url = urlparse(args.url)
    if parsed_url.scheme != "https" or parsed_url.netloc != "www.list.am":
        raise ValueError("Use an https://www.list.am URL")
    if args.html and not re.fullmatch(r"/item/\d+/?", parsed_url.path):
        raise ValueError("--html requires the corresponding /item/<id> URL")
    pipeline = ListingPipeline(delay=args.delay)
    try:
        if args.html:
            records = [checked_record(Path(args.html).read_text(encoding="utf-8"), args.url, pipeline)]
        elif re.fullmatch(r"/item/\d+/?", parsed_url.path):
            records = [checked_record(pipeline.fetch_page(args.url), args.url, pipeline)]
        else:
            records = []
            for item in pipeline.collect(args.url, args.pages, args.max_listings):
                if not is_long_term_rental(item):
                    continue
                checked = pipeline.parse_and_validate_record(item)
                if checked is None or not checked.get("title"):
                    raise ValueError("Invalid listing; refusing to publish an incomplete export")
                records.append({field: checked.get(field) for field in FIELDS})
            if pipeline.index_failures or pipeline.detail_failures:
                raise ValueError("Collection failed or was blocked; output was not replaced")
        if not records:
            raise ValueError("No valid listings; output was not replaced")
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        # Publish only a validated result; preserve the previous snapshot on failure.
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent,
                                             delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(records, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
            os.replace(temporary, output)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        print(f"Exported {len(records)} listing(s) to {output}")
    finally:
        pipeline.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="https://www.list.am/category/56")
    parser.add_argument("--html", help="Parse a manually saved item HTML file without network access")
    parser.add_argument("--output", default="data/raw/listam-probe.json")
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("--max-listings", type=int, default=3)
    parser.add_argument("--delay", type=float, default=2.0)
    args = parser.parse_args()
    if args.pages < 1 or args.max_listings < 1 or args.delay < 0:
        parser.error("pages/max-listings must be positive; delay must be nonnegative")
    try:
        export(args)
    except Exception as exc:
        print(f"Collection failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
