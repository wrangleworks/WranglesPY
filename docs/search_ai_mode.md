# AI Mode Markdown trials

Run [run_search_ai_mode.py](../tests/fixtures/search_ai_mode/run_search_ai_mode.py)
in VS Code with the repository's `.venv`
interpreter. The runner passes its JSON-style sample records as a DataFrame to
`wrangles.recipe.run`. Set `SERPAPI_API_KEY` and `OPENAI_API_KEY` in your
existing environment, or the ignored `.env` file when `python-dotenv` is installed.

The runner and [recipe](../tests/fixtures/search_ai_mode/search_ai_mode_test.recipe)
live together in `tests/fixtures/search_ai_mode/`. The fixture
[README](../tests/fixtures/search_ai_mode/README.md) describes their sample data
and live/offline commands. Credentials are loaded from the repository's `.env`,
and relative replay/output paths start at the repository regardless of the
current working directory.

## Why Markdown and downstream extraction

The trials led to a separation between retrieving search evidence and
interpreting product information:

- Google's answer structure varied between headings, paragraphs, nested lists
  and tables. Supplier names, prices and references also appeared in different
  shapes. Section-specific parsing in the search wrangle accumulated fragile
  rules for each variation.
- In three same-search-ID comparisons (INA, Renold and Belden), the body returned
  by SerpAPI `output=md` matched `reconstructed_markdown` after removing
  frontmatter and surrounding whitespace. Markdown simplifies retrieval; these
  trials did not demonstrate more accurate or more complete search results.
- Some API answers contained fewer specifications, prices or references than
  browser answers. Neither the response format nor our tests established the
  cause. Locale, browser session and generation variability remain possible
  factors; a successful request does not guarantee browser-equivalent coverage.
- Product identity now leads the query. `search.ai_mode` retains the original
  Markdown and separates metadata, `standardize.clean` repairs supported
  encoding/LaTeX artifacts, and `extract.ai` interprets identity, specifications,
  offers, source relevance and price-to-reference associations. Reference IDs
  connect offers to sources instead of relying on aligned list positions.

The raw response remains available for diagnosis and replay. Extraction can
still make mistakes or find an uncertain product match; it cannot recover
information absent from the retrieved answer. AI Overview remains a separate
enhancement, with reusable content helpers available for that future work.
The [AI Overview research notes](search_ai_overview_research.md) capture the
conditional two-request trial, source limitations and proposed next steps.

## Pipeline and outputs

```text
search.ai_mode (output=md)
  -> ai_mode_results (original Markdown body)
  -> ai_mode_metadata (JSON-compatible frontmatter and transport status)
custom.structure_search_response
  -> ai_mode_results_clean (description links moved out of the passage)
  -> ai_mode_metadata.google_product_url (when found in the description)
  -> original provider response saved when file output is enabled
standardize.clean
  -> ai_mode_results_clean (encoding/LaTeX repair)
merge.to_dict
  -> Input Product Information (Mfr, MPN, Description)
extract.ai
  -> Product Description, Match Confidence, Specifications, references, Pricing
validate source URLs and offer references in place
  -> captured Google viewer added to references as ID "00"
  -> ai_mode_structured_meta
```

The search wrangle retrieves one answer per input row. It does not group
headings, flatten tables, interpret prices, select sources or call an extraction
model. The Markdown body retains its original whitespace, links, citations and
text. YAML frontmatter becomes a dictionary; YAML dates become ISO strings.
Metadata also contains `query`, `query_index`, `input_row_id`, `search_id`,
`status` and `error`. Provider metadata and search parameters remain nested.

```yaml
- search.ai_mode:
    queries: search_query
    id: ID
    output: [ai_mode_results, ai_mode_metadata]
    client: serpapi
    threads: 5
    location: null
    country: null
    language: null
```

One output column returns the Markdown body; two add metadata. Direct Python
`wrangles.search.ai_mode(query)` returns a dictionary with those two keys; a
list of queries returns dictionaries in input order. Each recipe row must
contain one query string; explode query lists before searching.

Blank queries are skipped without a provider request. Provider errors, missing
or malformed frontmatter/status, and empty successful answers are explicit
failures in metadata. Non-successful or empty answers do not enter extraction.
The packaged Python caller selects SerpAPI's `google_ai_mode` API. Its fixed
`engine=google_ai_mode` and the operation's `output=md` identify the request.
A v5 External API Registry (ExAPI Registry) can set the endpoint, locale defaults, concurrency and raw
response preference. Explicit call values take precedence. The generated External API Catalog (ExAPI Catalog)
exposes the choice without a model field. [API configuration](api_configuration.md)

The client makes one synchronous SerpAPI request per nonblank query, without
retries, polling queued/processing jobs, or reading Google's browser token stream.
The trial uses `THREADS = 5` to run up to five independent synchronous searches
concurrently. This is local worker concurrency, not SerpAPI async mode.
`EXTRACT_THREADS = 1` processes extraction rows sequentially, and
`EXTRACT_RETRIES = 0` gives each row one extraction attempt; timeouts and failures
are returned for inspection instead of retried.
A successful provider response does not establish that Google returned every
available source.

This **replaces the experimental compact/complete/Markdown output contract**.
Remove `query_config` from `search.ai_mode`, change its outputs to the two shown
above, and perform structuring in subsequent wrangles. `query_config` is no
longer needed for response parsing. `n_results`, `num` and `google_domain` are
unsupported. These AI Mode parameter/output changes do not apply to
`search.retrieve_links`.

## Query and locale controls

The editable defaults near the top of the runner contain the input records,
paths, heading configuration, row limit, concurrency, extraction model,
reasoning, timeout/retries and locale. `NROWS = None` processes all rows.
The trial uses low reasoning effort for identity and source/offer associations; change
`EXTRACT_REASONING` alongside `EXTRACT_MODEL` to evaluate other settings.

The recipe's Jinja template begins with product identity:

```text
Search for RENOLD GY08B2S26I RENOLD SYNERGY GY08B2S26I DUPLEX CONN LINK. Summarize information in 4 sections: Product Description (1-3 sentences, plain text with no links) | Specifications (as name value pairs) | Pricing (including the supplier name and source link) | Results Summary (count of references and count of prices found). Use the exact section labels as headings. Do not ask follow-up questions.
```

`AI_MODE_QUERY` drives the heading labels and their instructions. Results Summary
is the fourth requested section, not an unheaded summary suffix. Its counts are
reported by Google, not independently calculated by the runner. Asking Google
to put its product-viewer URL in that summary proved unreliable; the runner now
captures it directly when linked in Product Description. The summary remains
part of the Markdown evidence;
this change does not add an `extract.ai` output column. The remaining suffix asks
for exact headings and no follow-up questions.
Only `Description`, `Mfr` and `MPN` supply product information;
`ID` identifies the row. Extra fields such as `query` and `part_codes` remain
available in the DataFrame and JSON snapshot but are not inserted into the query.
The generated `search_query` is the exact text sent as `q`.

`LOCATION`, `COUNTRY` and `LANGUAGE` default to `None`, which omits those
request parameters. Explicit country/language values map to SerpAPI `gl`/`hl`,
matching the aliases used by classic search. For example, set `COUNTRY = "uk"`,
`LANGUAGE = "en"`, and `LOCATION = "London, England, United Kingdom"` for a
localized trial. Conflicting alias values are rejected. Omitting locale does
not reproduce a signed-in browser's location, history or session context.

## Cleanup and extraction

`custom.structure_search_response` combines raw-response capture and description
link cleanup. It creates `ai_mode_results_clean`, leaving `ai_mode_results`
untouched. File output controls saving the provider response, not whether the
cleanup runs: live searches, replays and runs with `WRITE_OUTPUTS = False` all
use the same preparation step.

Within Product Description, inline and resolved reference links become their
visible labels, HTML anchors lose their destinations, and bare URLs disappear.
The known Google viewer instruction is removed from link labels as well. The
step recognizes ordinary Markdown headings, bold or colon labels, and the
headingless introductory description seen in older responses. Code examples
remain untouched. Unknown provider formatting can still require a fixture and
matcher update; `extract.ai` is also instructed to return link-free description
text without rewriting the wording.

Links in other sections, including Pricing and Results Summary, stay intact.
Description destinations that would otherwise disappear are retained in a
`Links from Product Description` evidence appendix, so the model can still select
relevant inline-only sources. The first Google product-viewer URL found in the
description is also saved in `ai_mode_metadata.google_product_url`, using the
existing URL sanitizer to remove tracking while preserving product parameters.
Additional destinations remain in the evidence. Capture uses the link destination,
not the presence of the viewer's UI instruction, and recomputes from the original
body on replay so stale URLs cannot carry over.
This step does not interpret specifications, prices or source relevance, and
there is no separate link-cleanup wrangle after extraction.

Next, `standardize.clean` applies `unescape_unicode` and `latex_to_text` to the
prepared column. It preserves Markdown line breaks and destinations, and leaves
unsupported formulas intact for the model. These cleanup controls remain opt-in
for other recipes.

The independent [`unescape_markdown`](standardize_clean_markdown.md) toggle can
remove Markdown punctuation escapes in prose. Enable it in deployed recipes only
after the updated package is available in their runtime; retain the separate
description-link and Google-viewer handling.

`merge.to_dict` builds **Input Product Information** from `Mfr`, `MPN` and
`Description`, retaining blank fields. `extract.ai` receives that dictionary
alongside `ai_mode_results_clean`. The original input identity and the search
evidence have distinct labels. Web search is disabled.

The extraction definition uses the final column names directly under `output:`;
there is no outer extraction object, presentation wrapper or dictionary-split
step. The outputs are:

- **Product Description**: the field definition asks for a verbatim copy of the
  description wording from cleaned Markdown, excluding its heading, hyperlinks,
  bare URLs and viewer instructions. No downstream helper rewrites it. The strict
  schema controls output keys and types; faithful, link-free copying is a model
  instruction.
- **Match Confidence**: `Certain`, `Likely` or `Uncertain`, assessing product
  identity against all three input fields. Certain requires matching manufacturer
  and exact part number plus a compatible description; Likely indicates a probable
  match with incomplete identity evidence; Uncertain covers conflicts, different
  variants or insufficient evidence. An answer that repeats the requested MPN
  while citing only other parts is Uncertain; discarded references still count
  when evaluating that conflict. It is not a rating of price accuracy or
  reference count. Skipped extraction defaults to Uncertain.
- **Specifications**: a list of records such as `{"name": "Voltage", "value": "12 VDC"}`.
- **references**: selected relevant source records, including sources without prices,
  plus the captured Google viewer under reserved ID `"00"` when present.
- **Pricing**: offer records associated with references by ID.

For specifications, pricing and references, extraction interprets prose, lists,
tables and links and removes residual formatting and UI text. Near-match parts
and unrelated pages must not support product-specific claims. Quoted offers
remain even when no usable supporting link was supplied. The search's concluding
summary remains in the Markdown; it is not appended to Product Description.

`record_examples` is a list. Each example's `input` is a dictionary matching one
DataFrame row: `Input Product Information` and `ai_mode_results_clean`. Its
`output` is a dictionary with the five direct output keys. The examples cover
supplier-link association and mismatched reference evidence whose claimed product
description is retained verbatim while confidence is Uncertain.

An offer has this shape:

```json
{
  "price": 13.15,
  "currency": "USD",
  "uom": "pack",
  "source": "Supplier A",
  "reference_ids": ["02"],
  "price_text": "$13.15 USD per pack of 10, excluding VAT"
}
```

Its reference is a separate record:

```json
{"id": "02", "source": "Supplier A", "url": "https://supplier.invalid/product"}
```

The existing source validator adds a captured viewer deterministically:

```json
{"id": "00", "source": "Google", "url": "https://www.google.com/search?ibp=oshop&prds=productid:123"}
```

This uses the URL observed in Product Description, not a model-generated URL.
No `"00"` placeholder is added when it is absent. The model's supplier/reference
IDs start at `"01"` and are not renumbered. A model-generated `"00"` is rejected
to prevent collisions; the viewer is a navigation reference and is not used as
a substitute for a supplier's offer reference.

IDs are local strings independent of Google's citation numbering. Join offers
and references by ID. Lists are **not positionally aligned or padded**. Multiple
offers may share a reference, and an offer may have multiple references.
Uncertain associations use an empty `reference_ids` list. Unknown price,
currency and unit are `null`; a dollar sign alone does not imply USD, and the
unit is never assumed to be each. `price_text` preserves ranges, quantities,
taxes, shipping and availability without currency conversion or unit pricing.

The final validator checks only reference and offer shapes, finite nonnegative
amounts, reference-ID integrity and whether each cleaned source URL occurs in
the supplied Markdown. It leaves Product Description, Match Confidence and
Specifications unchanged. It reuses the existing URL sanitizer to remove tracking parameters
such as `srsltid` while preserving functional parameters. It rejects invented
URLs and opaque redirects. Google product viewers are accepted only through
the captured `"00"` pathway, after checking the URL is still in the evidence.
It does not fetch sources,
match supplier names, decide relevance or reconstruct missing destinations.
Rejected references, unmatched IDs and unselected candidate URLs remain in
`ai_mode_structured_meta`. A `complete` status means these structural checks
passed, not that the content or supplier association has been fact-checked.

The Markdown/frontmatter and URL helpers are engine-independent so a future
`search.ai_overview` can reuse them. Overview retrieval is not implemented here.

## Known recurring glitch: injected description links and viewer text

Google's product-viewer UI text can be appended directly to a product name in
the first sentence of a description. The Markdown link is syntactically valid,
but its label includes `Go to product viewer dialog for this item.` and its
destination is a Google shopping viewer, not a supplier page. This is a provider
formatting artifact, not product information. Other responses include a viewer
link with a perfectly ordinary product label, or link a manufacturer catalog in
the same sentence. Matching the instruction alone misses these cases: Product
Description must not contain any links, regardless of destination or label.

Before cleanup (shortened product label and synthetic viewer URL):

```markdown
The [Renold \(GY08B2S26I\)Go to product viewer dialog for this item.](https://www.google.com/search?ibp=oshop&prds=productid:123) typically ranges in price...
```

Expected description prose, with the product wording retained:

```markdown
The Renold \(GY08B2S26I\) typically ranges in price...
```

The earlier repair removed only the exact viewer instruction, retaining the
hyperlink. Description link removal now belongs to `structure_search_response`,
alongside raw capture. Removed destinations remain in the evidence outside the
description. When one is a Google product viewer, it is captured for reference
`"00"` even when Results Summary omits it. The same applies to viewer links
without the UI instruction. Capture does not depend on asking the model to
recover the URL or waiting for another provider response.

When changing the provider adapter, recipe or cleanup path, check these stages:

- **Raw `ai_mode_results`:** the artifact may remain intentionally, preserving
  the provider response for diagnosis.
- **`ai_mode_results_clean`:** description prose must have no links or viewer
  instructions; product names, escaped punctuation and citations must survive.
  Pricing/reference links and removed description destinations must remain available.
- **Product Description:** links and viewer instructions must not reappear in
  the copied passage.
- **references:** a captured viewer appears once as `{"id": "00", "source": "Google", "url": "..."}`;
  supplier IDs and their price associations remain unchanged. No viewer means no
  `"00"` entry.

Different wording or markup may require an update. If it reappears, retain the
new raw response under `.data/`, add a small sanitized regression example, and
adjust the structuring step. Preserve original evidence and avoid deleting links
throughout the answer or rewriting product prose to hide the symptom.

[Regression coverage](../tests/test_search_ai_extraction.py) includes
the catalog-plus-viewer case without UI boilerplate, alternative link/heading
forms, the full recipe's cleaned model input, viewer capture when absent from
the summary, reserved-ID collisions, optional raw capture and replay preservation.
Keep those checks when refactoring this pipeline.

## Captures, replay and evaluation

Each run prints its output paths and writes uniquely named XLSX and JSON files
under ignored `.data/`. The workbook shows structured fields, cleaned Markdown,
metadata and validation diagnostics. The JSON snapshot preserves the complete
DataFrame without Excel's cell-length limit.

With `WRITE_OUTPUTS = True`, the recipe requests `include_raw_response` and
saves each complete provider response, including frontmatter, as a separate
`*_row001.md` file. It then replaces the metadata's large `raw_response` copy
with `raw_response_file`. Raw Markdown files and JSON are the full-fidelity
artifacts when a spreadsheet cell is too small.

Set `REPLAY_FILE` to a new-contract JSON snapshot to repeat cleanup and extraction
without calling SerpAPI. Relative paths start at the repository. New output
names preserve the earlier evidence. Replaying earlier Markdown snapshots drops
the retired `search_ai_extracted` and `ai_mode_result_structured` wrapper columns.
Snapshots from the retired three-output
contract must be recaptured or converted first. `EXTRACT_ENABLED = False`
skips the model call and needs no OpenAI key; model-produced fields remain empty,
Match Confidence is Uncertain, and diagnostics say `skipped`. The deterministically
captured Google reference is still retained for successful searches, including
when extraction is disabled or fails.
`WRITE_OUTPUTS = False` disables exports, and
`PRETTY_PRINT = True` prints returned records.

Offline tests cover Markdown transport, metadata errors, locale mapping, raw
capture/replay, failure skipping, actual recipe/schema integration with mocked
services, source validation and cleanup. Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_search-ai_mode.py tests/test_search_ai_extraction.py tests/test_standardize_clean_markup.py --basetemp .data/pytest_ai_mode -p no:cacheprovider -q
```

Use a new `--basetemp` path for each trial. Live extraction quality should be
reviewed against the retained original Markdown and the direct extraction columns.


## Implementation locations

The public functions remain under `wrangles.search`. Their implementations live
in [the search package](../wrangles/search/__init__.py), with private helpers for
[AI Mode transport normalization](../wrangles/search/_ai_mode.py),
[Markdown and source URLs](../wrangles/search/_content.py), and
[retrieval prompt rendering](../wrangles/search/_prompt_template.py).
Shared prose cleanup stays in `wrangles/_text_cleanup.py` for search and
standardization. Trial-specific reference/offer validation lives beside the
[fixture runner](../tests/fixtures/search_ai_mode/source_validation.py).
