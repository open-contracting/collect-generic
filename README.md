# Collect Generic

- [Polish procurement spiders](#polish-procurement-spiders)
  - [`poland`](#poland)
    - [Entry modes](#entry-modes)
    - [Notice resolution](#notice-resolution)
    - [Platform adapters](#platform-adapters)
      - [Marketplanet](#marketplanet)
      - [Logintrade](#logintrade)
      - [eB2B](#eb2b)
      - [SmartPZP](#smartpzp)
      - [ZETO PZP](#zeto-pzp)
      - [JOSEPHINE](#josephine)
    - [Output](#output)
      - [Manifest fields](#manifest-fields)
    - [Running](#running)
    - [Caveats](#caveats)
    - [Continuous collection](#continuous-collection)
  - [`poland_kio_orzeczenia`](#poland_kio_orzeczenia)
    - [Caveats](#caveats-1)
  - [`poland_uzp_kontrole`](#poland_uzp_kontrole)
    - [Caveats](#caveats-2)
  - [`poland_uzp_wyniki_kontroli`](#poland_uzp_wyniki_kontroli)
    - [Spider arguments](#spider-arguments)
    - [Caveats](#caveats-3)
  - [`poland_cpv`](#poland_cpv)
    - [Spider arguments](#spider-arguments-1)
    - [Caveats](#caveats-4)
- [Commands](#commands)
  - [`polandmanual`](#polandmanual)
    - [The queue](#the-queue)
    - [What arrives](#what-arrives)
    - [Paths and fields](#paths-and-fields)
    - [Safety checks](#safety-checks)
    - [Adding and filling rows](#adding-and-filling-rows)
    - [Ceding to a crawl](#ceding-to-a-crawl)
  - [`polandcheck`](#polandcheck)
  - [`polandplatforms`](#polandplatforms)
  - [`polandpzp`](#polandpzp)
  - [`polanduzpreparse`](#polanduzpreparse)

## Polish procurement spiders

### `poland`

Per-procedure file collector for e-Zamówienia (`ezamowienia.gov.pl`), Poland's national e-procurement platform. For each tender, writes:

- `tender.json`: the tender.
- `documents.json`: its documents, every version, including deleted ones, with `createDate`, `publishedDate`, `deleteDate` and `deleteReason`.
- `notices.json`: its contract notice and notice changes.
- `notices/<number>.{html,json}`: each notice's body, raw and parsed.
- `attachments/<documentId>__<filename>`: each document that still has a file.

The endpoints are in `generic_scrapy/poland/ezamowienia.py`'s docstring, as are those of each platform adapter and of TED in their modules.

#### Entry modes

- By default, walks e-Zamówienia's tender search, which only indexes procedures in progress (state `Initiated`).
- `-a from_date=2025-03-01 -a until_date=2025-03-31`: walks contract notices by publication date (both days included), which reaches closed procedures too. `from_date` defaults to 2021-01-01, when e-Zamówienia opened.

Both write under `data/poland/<crawl_directory>/<tenderId>/`, and skip tenders whose `tender.json` is already on disk.

- `-a notice_numbers=<csv>`: collects the tender documents of controls by the Public Procurement Office (UZP, *Urząd Zamówień Publicznych*), listed in a CSV. The CSV needs `control_id` and `notice_ids` (`; `-separated notice numbers from BZP, the Public Procurement Bulletin (*Biuletyn Zamówień Publicznych*), or from TED, the EU's procurement journal (OJ S or eForms), normalised as in `poland_uzp_wyniki_kontroli`). Optional `cn_split`, `art124_split` and `missing_identifier` columns set each control's priority group (`cn_test`, `art124_test`, `dev`, `art124_train`, `cn_aux`, assigned in that order), and `-a priority=cn_test,art124_test` selects groups. An optional `buyer` column names the procedure's buyer. An optional `procedure_url` column gives the procedure's page (on e-Zamówienia or a platform with an adapter), for a notice that links the buyer's page, which the spider can't search, or another procedure, and for a control without a notice number, which is otherwise skipped. A control isn't collected if its notices' buyers (or the `buyer`) differ, as when a notice number is taken from a document that cites another procedure; TED notices from buyers outside Poland are ignored. `-a sample=N` takes the first N controls in priority order, and `-a controls=KU_1_24,KU_2_24` selects controls by ID: to re-crawl a few controls, pass the full CSV with `-a controls`, rather than a CSV of those controls, so that their groups come from the current splits. If the CSV has split columns, every row of the manifest takes its group from the CSV after each crawl, as splits change; if it has none, a crawled row keeps its previous group.

#### Notice resolution

In the `notice_numbers` mode, each notice is resolved (in `generic_scrapy/poland/ezamowienia.py` and `ted.py`):

- BZP (Public Procurement Bulletin) notices: the procedure's e-Zamówienia tender, or, if it isn't run on e-Zamówienia, the procedure's web address in the notice.
- TED (Tenders Electronic Daily) notices, with the TED Search API and the notices' XML: the documents URL (or else the restricted-documents or submission URL), and the procedure's other notices, corrigenda included. The bid deadline is the notice's: the deadline for tenders or, in a procedure with two stages, for requests to participate, moved by each later eForms notice published before the deadline, or else set by the latest corrigendum that sets one. A time given with Poland's offset for the other season (+01:00 in summer) gets the offset for its date. The reference number is the latest contract notice's, as later notices can correct it.
- e-Zamówienia tender IDs (`ocds-148610-…`) and documents URLs (`https://…`) as is, for a procedure that its notices don't lead to: for example, a closed tender whose notices link only to e-Zamówienia's home page (the buyer's website often gives the ID), or a notice missing from Board/Search.

A documents URL on `ezamowienia.gov.pl` gives the tender ID. The files go under `data/poland_tender_documents/<control_id>/<tenderId>/` (set `-a output=…` to use another directory under `data/`, like `poland_kio_tender_documents`).

An e-Zamówienia document can be a link to another site instead of a file. The spider follows it (in `generic_scrapy/poland/links.py`): a shared Google Drive file or folder, a SharePoint or OneDrive sharing link, an ownCloud or Nextcloud share, or else a direct link, whose response is kept unless it's a web page. Each file in a folder becomes a document titled `<link's title> / <path in the folder>`. The files go under `<tenderId>/links/<document ID>/`, a folder's files as `<path in the folder>/<file ID>__<name>` (Google Drive's file ID, or the first 12 characters of the SHA-256 of SharePoint's server-relative path), as two names can be the same once unsafe characters are replaced. A subfolder whose listing fails, and the files past the first 2,000, are recorded as documents with an `error`.

#### Platform adapters

The spider uses every platform adapter (`marketplanet`, `logintrade`, `eb2b`, `smartpzp`, `zeto` and `josephine`), unless `-a platforms=` lists the ones to use, like `-a platforms=logintrade,eb2b`, or is empty, to use none. Check a platform's terms of use before adding an adapter for it. Its robots.txt doesn't apply: the spider fetches the documents of specific procedures, rather than crawling a site. Open Nexus prohibits automated downloading from `platformazakupowa.pl` and has reserved its database against text and data mining (art. 8a of the database protection act), so there is no adapter for it.

Each adapter is a mixin in `generic_scrapy/poland/<platform>.py`. On every platform, the spider downloads the SWZ (*specyfikacja warunków zamówienia*, the terms of reference), OPZ (*opis przedmiotu zamówienia*, the description of what's procured), contract terms, changes and answers first, then annexes and other files, each group from the smallest file to the largest, up to 2 GB each (sizes in decimal units: 1 MB is 1,000,000 bytes, as most platforms show them). It records but doesn't download design documentation (drawings, design archives) and bills of quantities (przedmiar, kosztorys inwestorski) over 100 MB; for a ZIP file, it lists the members from the archive's end with two small range requests. With `-a skip_large=false`, it downloads them too; one that fails to download keeps its `skipped` category alongside its `error`, so it doesn't count as a missing key document. Pricing forms (*formularz cenowy*; RCO, *rozbicie ceny ofertowej*; *kosztorys ofertowy*), technical specifications (STWiORB, *specyfikacje techniczne wykonania i odbioru robót budowlanych*; *opis techniczny*) and the PFU (*program funkcjonalno-użytkowy*, the functional and utility programme for design-and-build works) are always downloaded. With `-a downloads=false`, the Marketplanet, Logintrade, eB2B, SmartPZP, Zeto and Josephine adapters download no file that isn't already on disk, recording the error `not downloaded (downloads=false)`, to collect a procedure's pages, questions and notices quickly (e.g. after a change to the adapter). A response whose body is an HTML page (e.g. *Podany plik nie został znaleziony*, "the file wasn't found") is recorded as an error and not saved, unless the file is named `.htm` or `.html`.

Controls whose documents are on another platform, or on one of these that `-a platforms` leaves out, are `not_found` with `source` set to `platform:<host>`. Most documents URLs are the buyer's page on the platform, not the procedure's, and platforms can stop listing a procedure, or keep its files from the public.

##### Marketplanet

With the `marketplanet` adapter, a documents URL on a Marketplanet platform (`*.ezamawiajacy.pl`, `platformazakupowa.plk-sa.pl`, `zamowienia.*.lasy.gov.pl`, `zamowienia.um.warszawa.pl`, `zakupy.energa-operator.pl` or `portal.gaz-system.pl`) is either the procedure's page or the platform's home page, in which case the procedure is found by its reference number, or else its title. The spider saves the procedure page, its folders (like *Informacje o wynikach*, results) and every file in their files tables under `<control_id>/marketplanet-<id>/`, with the folder's name before the file's name in the document's title, like `Zmiana treści SWZ nr 12 / RCO - MP.zip`. A file's path is from its position on its page, as its link changes: `attachments/<NNN>__<name>` on the procedure page, and `attachments/<folder id>/<NNN>__<name>` in a folder. A folder whose page view still fails after retries is recorded as a document with an `error`, so the row isn't complete, and its files stored by an earlier crawl are kept. The file's role is from its name, or from its folder if its name gives none. It also saves each question in *Pytania i odpowiedzi* (questions and answers): its details page as `questions/<id>.html`, and its fields (the question's date, subject and text, and the answer's date and text) as `questions/<id>.txt`, a document with the role `qa`. It takes the bid deadline from the page (Energa labels it *Data zakończenia*). Downloads aren't cached, as a file's link expires. The platform of PKP PLK (*PKP Polskie Linie Kolejowe*, Poland's rail infrastructure manager; `platformazakupowa.plk-sa.pl`) sends about 0.1–0.2 MB/s per client, cuts downloads at random points and ignores Range requests, so a file over about 200 MB rarely completes (2 of 10 in a trial of one-at-a-time downloads with three attempts each). The spider doesn't download its files over 200 MB (or `-a host_max_size=<MB>`), and records the error `not downloaded (over 200 MB on this platform)`; such a file counts as a missing key document unless it's skipped.

A file's `state` is the files table's heading (e.g. *Pierwotne dokumenty zamówienia*, original procurement documents, or *Zmiana dokumentów zamówienia*, changes to them), and replaced files aren't marked as superseded.

##### Logintrade

With the `logintrade` adapter, a documents URL on `*.logintrade.net` is either the procedure's page (`zapytania_email,<id>,<hash>.html`) or the buyer's page, in which case the procedure is found by its reference number. The spider saves the procedure page and its attachments under `<control_id>/logintrade-<id>/`, each attachment as `attachments/<attachment id>__<name>`, and takes the bid deadline from the page.

Some buyers require a login for attachments, and some for every page, including the search (HTTP 401).

##### eB2B

With the `eb2b` adapter, a documents URL on `*.eb2b.com.pl`, `ezamowienia.krus.gov.pl` or `ezamowienia.ms.gov.pl` is either the procedure's page (`open-preview-auction.html/<id>`) or the buyer's page, in which case the procedure is found by its reference number. The spider saves the procedure page and the attachments list (as `attachments.json`), and downloads each attachment, under `<control_id>/eb2b-<id>/`. It takes the bid deadline from the procedure's data.

A file's `state` is the attachment's type (e.g. *Załączniki organizatora*, the organizer's attachments). Buyers' public lists show only procedures in progress, and a bidder's account adds only its own procedures, so archived procedures need another source.

##### SmartPZP

With the `smartpzp` adapter, a documents URL on `portal.smartpzp.pl` is either the procedure's page (`<buyer>/public/postepowanie?postepowanie=<id>`) or the buyer's page, in which case the procedure is found by its reference number, among finished procedures too. The spider saves the procedure page and downloads the documents in its documents table (*Dokumentacja Postępowania*, procedure documentation) under `<control_id>/smartpzp-<id>/`. It takes the bid deadline from the page. It also saves the questions and answers (*Korespondencja*): each as a text document with the role `qa` (`questions/<id>.txt`, beside the rendered panel). A message's attachment is noted, not downloaded, as the buyer also publishes its answers in the documents table.

##### ZETO PZP

With the `zeto` adapter, a documents URL on a buyer's instance of ZETO's *Platforma Zamówień Publicznych* (public procurement platform; `zamowienia.olsztyn.eu` or `przetargi.lubelskie.straz.gov.pl`) is either the procedure's page (`#/offer/<uuid>`) or the platform's home page, in which case the procedure is found by the notice's title and its reference number. The spider saves the procedure's data (as `procedure.json`) and downloads each of its attachments under `<control_id>/zeto-<uuid>/attachments/<attachmentUuid>__<name>`. It takes the bid deadline from the procedure (`offersDate`). The spider also saves the questions and answers (as `questions.json`), each as a text document with the role `qa` (`questions/<uuid>.txt`), listing its attachments by name: a bidder's letter of questions isn't public, and needs a login. The platforms' terms let anyone use the public area, to search procedures and read their public documents, without logging in.

##### JOSEPHINE

With the `josephine` adapter, a documents URL on `josephine.proebiz.com` (PROEBIZ's JOSEPHINE) is either a tender's page (`/pl/tender/<id>/summary`) or the buyer's profile (`/pl/profile/<id>`), in which case the procedure is found by its reference number. A notice can give several tenders' pages, of which the spider keeps the one with the reference number. The spider saves the tender page and downloads each file in its documents tables under `<control_id>/josephine-<id>/`, titled `<type> / <name>`. It takes the bid deadline from the page.

#### Output

The spider also saves the procedure's notices published before the bid deadline: each TED (Tenders Electronic Daily) notice's Polish PDF, under `<control_id>/ted/<publication number>.pdf`, and, for a procedure run on another platform, its BZP (Public Procurement Bulletin) notice's `Board/GetNoticeHtmlBody`, under `<control_id>/notices/`. Notices don't count towards a control's `status`.

The crawl writes, in the output directory:

- `manifest.json`: one JSON line per control, with the fields in [Manifest fields](#manifest-fields).
- `runs/<crawl_directory>.jsonl`: this crawl's rows, appended as each control finishes. A crawl deletes runs older than 30 days, unless one holds a control's latest row.
- `coverage.json`: counts by priority group and status, counts by source, the controls that aren't `complete`, the controls skipped for having no notice number, and `manual_comparison`. A crawl keeps the files of a row collected by hand (`collection: manual`), but if it stores files for that control, `manual_comparison` compares the two by SHA-256, leaving out the notices' copies: the number of files in both (`same`), and the `title`, `published_at` and `after_deadline` of each file `only_crawled` or `only_manual`. A person then decides which row to keep; the crawled row is in `runs/<crawl_directory>.jsonl`. `date_discrepancies` lists, by control, dates that disagree, for a person to review (nothing is changed): a final deadline before the original, a notice's deadline after the final or before the notice's publication, a file dated more than 3 days before the first contract notice (its dispatch, for a TED notice) or before a date in its name ("z dnia 03.03.2026"), a modified version ("po zmianie") dated the first notice's day, and an opening report dated before the final deadline's day (the platform's deadline can be a later round's).

When the crawl closes, its rows are merged into `manifest.json`, under a lock on `manifest.lock`, so that crawls of different controls can run at the same time (a script that writes the manifest should take the lock too, with `common.manifest_lock`): a row replaces the existing row for its control, but keeps that row's stored documents that the crawl didn't store, including those the platform no longer lists unless the crawl stored their file again. Notices that the crawl didn't find aren't kept, unless the control has no notice number (only a `procedure_url`), in which case its original deadline is kept too. Documents match by e-Zamówienia's document ID or a stable file URL, where unique in the row; else by title and file name; else by file name and publication date, as a title can change. A failed link keeps the files stored from it. The merged row's `after_deadline`, `first_appeal_at` and status are computed from all its documents. A file dated by day only (midnight) on the deadline's day is after it if its title is the opening report or the amount for the contract. In an open procedure (per its TED notices) or a basic one (*tryb podstawowy*, per its BZP notice), if an opening report precedes the platform's deadline, the final deadline is the latest notice deadline before that report: the platform's is for additional offers (art. 248), final offers after negotiations (art. 275 pkt 2 and 3) or a repeated step. A notice after the opening that sets a later deadline (lots with their own deadlines) leaves it as is. A file that a crawl with `-a downloads=false` didn't download keeps the earlier row's reason (`error`), if any, and has `download_pending`; `coverage.json`'s `pending_downloads` counts them by control, for a later crawl without that option. The spider never overwrites a downloaded file. It checks a stored file against the platform's SHA-256 (eB2B, ZETO PZP), or against the listed size where the platform rounds it (Marketplanet, Logintrade: a size outside the rounding shows a change; one inside it can't tell). If the file changed, the spider downloads it again and saves it beside the earlier one, with the first 8 characters of its SHA-256 added to its name (before a split archive part's extension, like `.zip.001`), and records `remote_changed` (`previous_path`, `previous_sha256`). If a part of a split archive changed, every part is downloaded again and saved with the first changed part's suffix, so that the new parts form a set. Links and SmartPZP's documents are downloaded on every crawl: an unchanged file isn't written again, and a changed one is saved the same way. An existing row collected manually keeps its files and deadlines, and takes the notices the crawl found (with their own deadlines), in place of its copies of the same notices. Any other existing row is kept as is if the crawl found no notice and stored no file. If the crawl found the notices but stored no file, the row keeps its files, with the notices and deadlines found now. Delete a manual row to re-crawl its control. Re-crawling a control with a `repacked` archive downloads the original archive again.

##### Manifest fields

The fields are grouped by who uses them. The first group of each list is the stable interface for the store's readers. The spider and the commands use the second, to match files across crawls, re-check them and merge rows, and the third records how a row was collected, for maintainers: both can change with the code. Two kinds of field repeat other data. *Cached* fields are recomputed at each merge, from the row's documents or from the saved file, and kept so that the manifest can be read without the files. *Derivable* fields repeat another field.

Each row has:

- For consumers:
  - `control_id`, `notice_ids` and `procedure_url`, as in the CSV, with the URL found if the CSV has none.
  - `bid_deadline_original`: the deadline in the procedure's first contract notice, of the kind the control cites (TED or BZP).
  - `bid_deadline_final`: the deadline in effect at the end (see the merge, above).
  - `bid_deadline_original_kind` and `bid_deadline_final_kind`: `tenders`, or `requests` for a deadline for requests to participate (the first stage of a restricted or negotiated procedure, or a competitive dialogue), from the notice that sets the deadline, or else the platform's page (Marketplanet's *składania wniosków*). Absent if unknown.
  - `status` (cached): `complete` if every key file published before the bid deadline is saved, `partial` if some are, and `not_found` if none is. Every file other than notices is key, unless it's design documentation or a bill of quantities that wasn't downloaded (`skipped`), or a version that the buyer deleted or replaced (`superseded`). A row with `documents_restricted` is `partial` only if no file published before the deadline is stored.
  - `reason`: why a row isn't `complete`.
  - `documents`: the procedure's files and notices, below.
- For collection:
  - `group`: the priority group, from the CSV's splits.
  - `source`: `ezamowienia`, `platform:<host>` or `unresolved`.
  - `contract_type`: `works`, `supplies` or `services`, from the notice.
  - `collection`: `crawl`, or `manual` for documents collected by hand (see [Hand collection](#polandmanual)).
  - `documents_restricted`: a TED notice gives only a restricted documents URL, so the documents may need access, like an account or a request. Many buyers give a public platform as that URL, whose public page may not list the documents.
  - `key_unavailable` (cached): the `role` and `title` of each key file without a file.
  - `unavailable_note`: for a manual row, why it isn't complete, where its documents don't show it, like "interim: collect again after the bid deadline", from `polandmanual --unavailable-note`. It makes the row `partial`, and is added to its `reason`.
- For maintainers:
  - `crawl`: the crawl directory's name, if crawled.
  - `tender_ids` (derivable): e-Zamówienia's tender ID, which is also in its `procedure_url`.
  - `files_skipped` (cached): the skipped files, counted by category.
  - `first_appeal_at` (cached): when the first `appeal` document was published. It isn't a cutoff for model input: in a two-stage procedure, the first appeal can precede the SWZ's.
  - `notes_path` and `page_text_path`: a manual row's notes and page text (see [Hand collection](#polandmanual)).

Each document has:

- For consumers:
  - `path`: relative to the output directory, or null if there's no file.
  - `title` and `published_at`.
  - `after_deadline` (cached): published after the bid deadline (see the merge, above).
  - `superseded`: deleted or replaced by the buyer.
  - `state`: the platform's state or heading for the file, like e-Zamówienia's `DeletedAutomatically` or Marketplanet's files table heading.
  - `notice`: a notice's copy, from TED, BZP or e-Zamówienia. A platform file named as a notice has the role `notice` or `notice_change`, without `notice`.
  - `bid_deadline`: the bid deadline that a notice set when it was published (`published_at`), as later notices can change it, with its offset: a TED notice's, from its XML; a BZP notice's, from item 8.1 of a contract notice or the new term of a notice of change that changes 8.1; and that of a platform's PDF copy of a BZP notice, or of a pre-eForms TED corrigendum that gives a time, read from its text. Null or absent if the notice sets none. In a procedure with two stages, notices give the deadline for requests to participate, as the deadline for tenders is in the invitations to the second stage.
  - `bid_deadline_kind`: `tenders` or `requests`, for a `bid_deadline`: from an eForms notice's element (BT-131 or BT-1311), a pre-eForms notice's procedure type (a corrigendum takes its procedure's), or a BZP notice's item 8.1 (*składania ofert* or *wniosków*). Absent if unknown, like a platform's copy of a pre-eForms corrigendum.
  - `size`: bytes, from a platform's files table.
  - `skipped`: `design_documentation` or `bill_of_quantities`, for a large file recorded but not downloaded.
  - `members` (cached): for a saved ZIP file, or the entry point of a split set, each member's `name`, `size`, `crc` and `dir`, in the central directory's order, with names decoded by nutcracker's `zip_name`. A ZIP member has its own `members`, up to three levels deep. 7z and RAR files aren't listed, as their names are Unicode.
  - `sha256` (cached): of the saved file.
  - `repacked`: for an archive repacked without drawings and design documentation, to save space: `at`, the `original_parts`' `path`, `size` and `sha256`, and the `removed` members' `name`, `size` and `crc`.
  - `repacked_into`: for another part of a repacked split set, whose file was deleted, the new archive's path.
- For collection:
  - `role`: `swz`, the terms of reference; `opz`, the description of what's procured; `ppu`, the draft contract terms, *projektowane postanowienia umowy*; `annex`; `swz_change`; `qa`, questions and answers; `appeal`, `notice`, `notice_change` or `other`, from its name. `appeal` covers appeals, calls to join them, the buyer's answers and the rulings of KIO, the National Appeal Chamber, *Krajowa Izba Odwoławcza*.
  - `url`, `file_name` and `document_id` (e-Zamówienia's): to match the file across crawls.
  - `error`: why there's no file. A link to another site that fails or leads to a web page counts as a missing file.
  - `download_pending`: not downloaded by a crawl with `-a downloads=false`.
  - `remote_changed`: for a file that changed on the platform since an earlier crawl, the earlier version's `previous_path` and `previous_sha256`.
  - `file_size` (cached): of the saved file.
  - `data_path`: a TED notice's XML, its data in full (eForms, or TED's earlier schema), saved for every notice. Its PDF, saved only for a notice published before the bid deadline, is at the same path with `.pdf`.
  - `dispatched_on`: the day a TED notice was sent to TED, which publishes it days later (for `date_discrepancies`).
  - `contents`: for a skipped ZIP file, each member's name and size.
- For maintainers:
  - `modified_at`: for a file in a shared folder, from the folder's listing, as shared files can change after the link is published.
  - `delete_reason`: e-Zamówienia's reason for deleting a file.

#### Running

The spider collects 8 controls at a time (or `-a concurrent_controls=<n>`), in priority order, and a control waiting out eB2B's download limit lets another start. To stop a crawl cleanly, send SIGUSR1 to the Scrapy process (not `uv`), like `kill -USR1 $(pgrep -f 'python.*scrapy crawl poland')`: the controls in progress finish, the others are skipped, and the crawl writes `coverage.json`. A re-run re-collects every control, but skips platform files already on disk. After a crawl, [check the store's procedures](#polandcheck).

For controls and KIO cases that you'll analyse, collect every file, with `-a skip_large=false`: the analysis decides which files to use. A file the spider can't collect goes to hand collection, except PKP PLK's files over 200 MB.

Attachments and notice bodies are cached under `.scrapy/data/poland/_httpcache/`. API responses aren't cached, so re-runs see new documents.

#### Caveats

- e-Zamówienia deletes a procedure's files 3 months after it moves to *Zawarta umowa* (contract signed), *Unieważnione* (cancelled), *Anulowane* (withdrawn) or *Rozstrzygnięte* (awarded) (§8(12) of the platform's terms of use). Their documents stay in `documents.json` with state `DeletedAutomatically`, but the download returns HTTP 400 (*Brak załącznika dla wskazanego dokumentu*, "no attachment for the document"), so the spider doesn't request them. Files of procedures still in state `Initiated` are kept, however old.
- e-Zamówienia's tender search lists only tenders in progress. A TED (Tenders Electronic Daily) notice that links only to e-Zamówienia's home page can't be matched to a closed tender, so the control is `not_found` with `source` set to `platform:ezamowienia.gov.pl`.
- `ted.europa.eu` can answer with an AWS WAF (web application firewall) challenge (HTTP 202, empty body) instead of the notice XML, and the TED Search API with HTTP 429. Such controls are `unresolved`, with that reason. Re-run later.
- `Board/Search` returns at most 10 results per page, and can time out (the spider retries). The date mode makes about 100 requests per day of notices.
- `bid_deadline_final` comes from the e-Zamówienia tender's valid submission term or the platform's procedure page, when there is one, and otherwise from the TED notices. A buyer can extend the deadline without a TED notice, so if a document published after the TED deadline (other than an opening, award or appeal document) shows that it was extended, `bid_deadline_final` is empty.
- Follow-up notices (award, agreement, performance) aren't collected. See [#40](https://github.com/open-contracting/collect-generic/issues/40).

#### Continuous collection

The proof of concept collects documents after a control result by the Public Procurement Office (UZP) or a ruling by the National Appeal Chamber (KIO) is published, and doesn't archive procedures in advance. To collect for new results continuously, rather than archive all procedures (BZP, the Public Procurement Bulletin, published 142,425 contract notices in 2025), see [#61](https://github.com/open-contracting/collect-generic/issues/61):

1. **Follow new KIO rulings.** Appeals are lodged and decided while the procedure is open, so resolving each new ruling's notices (`poland_cpv`, then this spider's `notice_numbers` mode) within a few weeks should find most files online.
2. **Archive procedures above the ex-ante control thresholds** (€20m for works, €10m for supplies and services) when they're published, with the date mode and a value filter that doesn't exist yet. That's a few hundred procedures a year; at the tender store's 0.2 GB per control, about 50–100 GB.
3. **Don't archive the rest.** Ad-hoc controls take place after the procedure (a median of 436 days from bid deadline to result), so their documents need another source, like the copies submitted for the control.

Only some platforms need an archive. In the stores (November 2026), e-Zamówienia had deleted the files of 41 of 61 KIO cases and 17 of 35 controls that it hosted, whereas other platforms still served files for most of theirs (88 of 127 KIO cases and 200 of 249 controls, some from 2022–2023). eB2B shows only procedures in progress, so it needs archiving too. platformazakupowa.pl (Open Nexus) hosts about 28% of both stores' procedures and keeps them, but forbids automated downloads, so its procedures need hand collection, or Open Nexus's permission. PKP PLK's (Polish Railway Lines') files over 200 MB can't be collected at all.

### `poland_kio_orzeczenia`

Walks `/Home/Details/<id>` on `orzeczenia.uzp.gov.pl` and writes one row per ruling (*orzeczenie*) of KIO, the National Appeal Chamber (*Krajowa Izba Odwoławcza*): both rulings on appeals and resolutions on objections to the Public Procurement Office's control results (KIO/KD). Discovers the upper ID bound by binary search at startup; pass `-a max_id=N` to skip the probe, and `-a min_id=N` to stop at an ID (e.g. the previous crawl's highest, to collect only new rulings). Keeps only rulings from 2023 onward by default (compared by year); pass `-a from_date=2016-01-01` to go further back.

#### Caveats

- The `articles` field comes from the `Kluczowe przepisy ustawy Pzp` (key provisions of the Public Procurement Law) block — an editorial short list maintained by the search engine, not an exhaustive extraction of every article cited in the ruling's body. Use it for "which articles drive disputes", not "every mention".
- The same KIO archive includes citations under both the current Pzp (*Prawo zamówień publicznych*, the Public Procurement Law of 2019, in force from 2021) and the prior Pzp 2004. Articles that exist in only one regime can show up with sub-clause combinations that look wrong in the other (e.g., `art. 16 ust. 1` makes sense in Pzp 2004 but not in Pzp 2019, where art. 16 has no `ust.`). The spider preserves these as-is.
- Some older rulings (mostly pre-2015) have neither an `issue_date` in the metadata nor a `/YY` year suffix in the case number; those are dropped because their date cannot be determined.
- `orzeczenia.uzp.gov.pl` has been observed to rate-limit large bursts (one run with `CONCURRENT_REQUESTS=32` against the full 34k ID range slowed to ~1 req/sec mid-crawl). If you hit it, throttle with `-s DOWNLOAD_DELAY=0.1 -s CONCURRENT_REQUESTS=8`.

### `poland_uzp_kontrole`

Walks the 17 violation-category landing pages under `gov.pl/web/uzp/informacje-o-wynikach-…` (information on the results of controls, *kontrole*, by the Public Procurement Office, UZP). Writes one row per finding with title, violation summary (carrying inline references to articles of the Pzp, the Public Procurement Law) and the attached PDF URLs.

#### Caveats

- Scope is "postępowania wszczęte od 28.07.2016" (procedures started from 28 July 2016) only. The pre-2016 archive is a separate page not crawled by this spider.
- Contracting-authority names in UZP findings are often anonymised, which limits joining findings back to specific named tenders.
- No `from_date` filter — the full corpus is re-fetched on every run (it's small: ~400 records in seconds).

### `poland_uzp_wyniki_kontroli`

Collects every PDF of a control result (*wynik kontroli*) by the Public Procurement Office (UZP) published on the year pages of [kontrole uprzednie](https://www.gov.pl/web/uzp/kontrole-uprzednie) (ex-ante, 2023 onward) and [kontrole doraźne](https://www.gov.pl/web/uzp/kontrole-od-2021-roku) (ad-hoc, 2021 onward), discovering the year pages from the parent pages' links. Unlike `poland_uzp_kontrole`, which crawls the anonymised findings by violation category, this crawls the full results per control.

For each file, saves the PDF and its text under `data/poland_uzp_wyniki_kontroli/<crawl_directory>/files/<uuid>.{pdf,txt}`, and writes one JSONL row per file to `files.json` with:

- `control_id`, normalised like `KU_12_25` (an ex-ante control, *kontrola uprzednia*), `KND_132_21` (an ad-hoc control, *kontrola doraźna*) or `KUD_2_25` (`WKU` becomes `KU`). If a title omits the year, the year page's is used. A file about two controls (`KND_20_22_i_KND_21_22`) gets a row for each.
- `kind` (`ex-ante` or `ad-hoc`, from the parent page), `year`, `title`, `filename`, `url`, `size` and `path`.
- `file_kind`: `result`, `objections_ruling`, `correction`, `recommendations_confirmation`, `annex`, `kio_resolution`, `not_controlled` or `other`, from the title and filename, then the opening of the text.
- `text_status`: `text`, `ocr` or `empty`.
- The header fields `authority`, `contract_type`, `subject`, `procedure_type`, `procedure_start`, `notice` (as written), `notice_ids` (normalised), `value` (as written) and `result_date`; the value's figures, `value_figures` (each amount after *Wartość zamówienia*, the contract value, in the header, in PLN and EUR, with its label); `value_pln` and `value_eur`, the controlled procedure's value (the figure labelled as controlled, like *kontrolowane zamówienie*, the controlled contract, or else the first); and `whole_value_pln`, `whole_value_eur` and `whole_value_label`, the first figure labelled as the whole contract or project, like *całkowita wartość zamówienia* (the contract's total value), *część zamówienia o wartości* (part of a contract worth) or *wartość całego projektu* (the whole project's value) (it can be the controlled procedure's value, and a project's value isn't necessarily a contract's); then `outcome` (`breach` or `no_breach`), `breach_statement`, `breached_articles` (like `art. 99 ust. 4`, article 99 paragraph 4) and `law` (`2004` or `2019`).

At the end of the crawl, writes one row per control to `controls.json` and `controls.csv`, with the columns `control_id`, `kind`, `year`, `outcome`, `authority`, `contract_type`, `subject`, `procedure_type`, `procedure_start`, `notice`, `notice_ids`, `value`, `result_date`, `files` and `urls`, plus `value_pln`, `value_eur`, `whole_value_pln`, `whole_value_eur`, `whole_value_label`, `value_figures`, `file_kinds`, `law`, `breached_articles` and `breach_statement`. In the CSV, multiple values are joined with `; `. Header fields come from the control's result files first: those with a text layer, then the earliest by `result_date` (a control split into parts has one result per part). `outcome` is `not_controlled` if a file says so, `breach` if any result (one per part, for a control split into parts) finds a breach, and otherwise the first outcome found.

A header table is read from the PDF's text in stream order. If that lists the labels without their values (a table laid out in columns), or gives fewer fields than reading the text line by line (each line's words left to right, so that a row's label and value are together), it's read line by line, and failing that (with `-a ocr=true`) from the OCR of the first pages at 300 dpi. A header read column by column (all labels, then all values) is matched value by value, in the labels' order. A field whose match starts with another label is left empty. Dates are as written, like `01.10.2024` or `1 października 2024`.

Notice numbers are normalised as `YYYY/BZP NNNNNNNN/VV`, `YYYY/S NNN-NNNNNN`, `NNNNNN-N-YYYY` (pre-2021 BZP) and `N-YYYY` (TED eForms, no leading zeros).

Each TED notice's XML is saved as `ted/<N-YYYY>.xml`, and each BZP notice since 2021 as its e-Zamówienia Board/Search results, `bzp/<YYYY-BZP-NNNNNNNN-VV>.json`, and its HTML beside them (pre-2021 BZP notices aren't saved). A number without its version (`YYYY/BZP NNNNNNNN`) is read as the procedure's contract notice. `controls.csv` gives the values of each control's contract notice (else its first notice), apart from the header's, in the columns `notice_number`, `notice_form` (like `ContractNotice` or `F02_2014`), `notice_authority`, `notice_contract_type` (`works`, `supplies` or `services`), `notice_subject`, `notice_procedure_type` (TED's code, like `open`, or the BZP notice's words after *w trybie*, like `podstawowym`, basic), `notice_date` (a TED notice's dispatch date, or a BZP notice's publication date), `notice_value` (the estimated value and currency, if given) and `notice_mismatch`, which lists why the notice might be another procedure's: `buyer` if neither its buyer nor its title is similar to the header's, and `date` if it's a contract notice, which starts an open procedure, and `procedure_start` isn't within a day of its date, or for TED, of its publication up to 5 days after dispatch. Some results cite another procedure's notice, or give the wrong year.

Breached articles are read from the breach statement, which opens with *stwierdza naruszenie*, *stwierdzono naruszenie* or *informuje o stwierdzonym naruszeniu* (finds, found or reports a breach) and closes at *UZASADNIENIE* (statement of reasons) or, in objections rulings, *Pismem z dnia* ("by letter of") or *Zamawiający wniósł* ("the buyer lodged"). Articles 596–620 (the control provisions), articles of other statutes and regulations, and articles cited as references (*o którym mowa w*) are excluded, and ranges (`ust. 4-6`) are expanded.

#### Spider arguments

- `-a ocr=true`: OCR the PDFs that have no usable text layer, with `tesseract -l pol` on 200 dpi page renders. [Tesseract](https://tesseract-ocr.github.io/) and its Polish language data must be installed (on macOS, `brew install tesseract tesseract-lang`). It also OCRs the first pages of a result whose header table isn't in its text. OCR text is cached under `.scrapy/data/poland_uzp_wyniki_kontroli/_ocrcache/`, so re-runs don't repeat it.

PDFs are cached under `.scrapy/data/poland_uzp_wyniki_kontroli/_httpcache/`. The parent and year pages aren't cached, so new files are found on re-runs.

#### Caveats

- About 15% of PDFs are scans, and a few more have a text layer in which every word with a Polish letter is missing (their fonts lack a Unicode map). Both are `text_status=empty` without `-a ocr=true`, and their fields are empty.
- For some ad-hoc controls, only the objections ruling is published, so the header fields are empty.
- `outcome` is that of the result, not of any later objections ruling. If the objections are upheld (*uwzględnienie zastrzeżeń*), read the ruling.
- The parsing is regular expressions over flattened text. OCR errors and unusual layouts can leave fields empty or wrong. A few breaches have no `breached_articles`, because the statement opens unusually (*dopuścił się naruszenia*, committed a breach) or its list is missing from the text layer.
- Value labels are read from the text around each figure, so check `value_figures` before relying on `whole_value_*`. Where the header is laid out in columns, the labels are separated from their figures, and the labels in `value_figures` can be empty or wrong.

### `poland_cpv`

Joins rulings of KIO (the National Appeal Chamber) and findings of UZP (the Public Procurement Office) to the CPV (Common Procurement Vocabulary) codes of their procedures. For each record produced by `poland_kio_orzeczenia` and `poland_uzp_kontrole`, downloads the associated PDF, extracts the text of the first 20 pages with pypdfium2, regexes out notice numbers from BZP (the Public Procurement Bulletin) and TED (Tenders Electronic Daily, the EU's procurement journal), and looks each up:

- BZP via `mo-board/api/v1/Board/Search?NoticeNumber=…` (Polish procurements).
- TED via `POST api.ted.europa.eu/v3/notices/search` (above-EU procurements).

Writes one JSONL row per (source, record_id, notice) under `data/poland_cpv/<crawl>/joined.json`, with `notice_kind` set to `BZP` or `TED` so you can tell which source resolved the CPV. CPV codes are normalised to the 8-digit base form (no trailing check digit) so BZP- and TED-resolved codes are directly comparable.

PDF and lookup responses are cached under `.scrapy/data/poland_cpv/_httpcache/` (Scrapy resolves a relative `HTTPCACHE_DIR` against the project's `.scrapy` directory), so re-runs after regex / extraction tweaks don't re-hit the servers.

#### Spider arguments

- `-a articles=99.1,99.4,433,436`: only process KIO rulings that cite these articles. `N.U` matches art. N ust. U (any pkt); a bare `N` matches art. N (any ust., any pkt).
- `-a kio_crawl=…` / `-a uzp_crawl=…`: read a specific `crawl_directory` instead of the latest.

#### Caveats

- Many KIO rulings are procedural ("umorzenie postępowania", discontinuance of the appeal proceedings) and don't cite the notice in the PDF text at all; the spider records these with `pdf_status=no_notice`.
- Some KIO/UZP PDFs are scanned images — text extraction returns empty, surfaced as `pdf_status=empty`. OCR is out of scope.
- TED's current Search API does not reliably index pre-migration (~pre-2019) notices, so older TED references show up as `lookup_hit=false`. About half our UZP TED references are in that older range.
- UZP findings are partly anonymised and the notice number may be redacted in the published "Informacja o wyniku kontroli" (information on the control's result) PDF.
- A full run is slow: PDF parsing in the Scrapy event loop is sequential, so ~10k records take several hours. The HTTP cache means re-runs after that are fast.

## Commands

### `polandmanual`

Files that the spider can't collect are collected by hand, and added to the store with `scrapy polandmanual add` or `fill`. Their row is manual (`collection: manual`), so crawls keep its files and add only notices (see [Output](#output)), until `scrapy polandmanual cede` replaces it with a crawled row. Prefer a crawl, which others can repeat: collect by hand only when no adapter can, or for a platform that few controls use.

#### The queue

The tasks are in a hand collection CSV, one row per task (a control can have several), with:

- `priority`: a number, lowest first, and its category, like `3 test negative` or `9 files not collected, lowest (design documentation, bills of quantities, other technical files)`.
- `control_id`, `labels` (the case's labels and splits, then what's missing, like `key files: PFU`) and `status` (the row's status in the store, at the time).
- `what_to_collect`: the files, each with its size and publication date, and how to get them. A done task says so, like "Superseded on 2026-11-28: a crawl has every file collected here".
- `procedure_url`, `notice_ids` and the case's `authority` and `subject`.

To let a browser agent read the queue, serve a copy over HTTP, so that it never reads a half-written file, from a folder that holds nothing else: `python3 -I -m http.server 8765 --bind 127.0.0.1` serves it at `http://127.0.0.1:8765/hand_collection.csv`, on this machine only. Copy the CSV there again after changing it.

#### What arrives

- **A control's folder**, usually zipped as `<control_id>.zip` with one `<control_id>/` folder inside. It holds the files, in subfolders as on the platform, a `notes.txt` and sometimes a `page.txt` (the text of the procedure's page). `notes.txt` has:
  - a `Source:` or `Source URL:` line with the procedure's URL;
  - a `Bid deadline...: YYYY-MM-DD HH:MM` line, in Polish time (other text can follow the date);
  - a `DOWNLOADED` section, with a line per file that gives its publication date and name, in any of the formats used so far, like `- 2022-04-27 [Zmiana SWZ nr 11] Załącznik nr 10.docx (0.02 MB)`, `2026-08-18 12:07 | SWZ.pdf | 463.83 KB | Proceeding` or `- SWZ.pdf (2025-04-11 08:13:00, procedure attachment, 326 KB)`. A date is `YYYY-MM-DD` or `DD.MM.YYYY`, with an optional time. The section ends at a heading line: `SKIPPED`, `NOT …`, `NOTES`, `MISSING`, `INCOMPLETE` or `FAILED`;
  - other sections, like `SKIPPED` or `NOT AVAILABLE`, for people to read.
- **PKP PLK's wrapper zips.** PKP PLK's platform (`platformazakupowa.plk-sa.pl`) wraps each download in a zip named `YYYYMMDDHHMM_Specyfikacja.zip` or `YYYYMMDDHHMM_Dokumenty.zip` (`… (1).zip` if repeated), whose members are the platform's files. They come without notes; a separate notes zip (`<control_id>/notes_*.txt`) says which files are in which.
- **Loose files**, like large archives that the browser saved directly, with the platform's file names.

#### Paths and fields

Files are stored as received, never repacked: a control's zip and PKP PLK's wrapper zips are read member by member, and other files (archives included) are copied as they are. A file's path is `<control_id>/<host>-<platform procedure id>/<subfolders as on the platform>/<name>`, NFC-normalized, beside `notes.txt` and `page.txt`. Its title is `<folder> / <name>`, or its name.

Each document has `path`, `url` (null), `title`, `file_name`, `size` (the received file's), `published_at` (its line's date in the notes, in Polish time), `role` (`names.file_role`: from the file's name, else from its title, as a crawl does), `superseded` (false), `state` (null) and `after_deadline`, then `sha256`, `file_size` and `members` (`common.describe_file`) and, for a PDF copy of a notice, `bid_deadline` (`common.copy_deadline`).

A new manual row has `collection: manual`, `source: platform:<host>`, `procedure_url`, `bid_deadline_final` (and `bid_deadline_original`, if empty), `notes_path` and `page_text_path`, and no `crawl`. It keeps the crawl's notices; the crawl's other files leave the row, but stay on disk. An e-Zamówienia row (`source: ezamowienia`) keeps its source, its URL and all its documents, including its list of deleted files. Then `poland.rows.finish()` sets each document's `after_deadline` (`after_deadline()`), the row's `first_appeal_at` (`first_appeal_at()`) and its status (`set_status(row, files(row["documents"]))`): `complete` if every key file (not a notice, not `skipped`) published before the deadline is stored, else `partial`, with `reason` "N of M key files unavailable" and `key_unavailable`. Filling a row's missing files sets `first_appeal_at` and the status the same way, without changing its other documents.

#### Safety checks

- **Untrusted files.** The commands only read, hash and copy the received files, and read the text of a PDF copy of a notice, as the spider does. Nothing in them is executed or opened by another program. A zip member with an absolute path, a `..` part, a drive letter or a control character (nutcracker's `safe_member`), or that is a symlink, stops the command, as does a symlink among the given files or in a control's folder. macOS's `__MACOSX/`, `._*` and `.DS_Store` files are skipped.
- **No data loss.** Each command is a dry run, unless `--apply`. It holds the store's lock (`common.manifest_lock`) throughout. Before writing, it checks that collect-generic's copy of the store's manifest (`manifests/<store>/manifest.json`, or under `--manifests`) is the same as the store's. It never overwrites a file: each destination must not exist, and each copy's size must be the received file's. Then it writes the manifest atomically (`common.write_manifest`), updates `coverage.json` (counts, `not_found`, `date_discrepancies` and `pending_downloads`), and copies both to `manifests/<store>/`.
- **Replacing a manual row** (`--replace`) keeps the row's stored files that the batch doesn't have, as a crawl does. A received file identical to a stored one (by SHA-256) isn't copied again. A different file at the same path is saved beside it, with the first 8 characters of its SHA-256 added to its name, as the spider does, and a different `notes.txt` or `page.txt` as `notes_2.txt` or `page_2.txt`.

#### Adding and filling rows

Run the commands from the repository's root. Each takes a store under `FILES_STORE` (`poland_tender_documents` or `poland_kio_tender_documents`). Read the dry run's output, then run it again with `--apply`.

**A control's folder, or its zip,** becomes the control's manual row:

```
scrapy polandmanual add poland_kio_tender_documents ~/Downloads/KIO_4278_26.zip
scrapy polandmanual add poland_kio_tender_documents ~/Downloads/KIO_4278_26.zip --apply
```

It prints the row's folder, its files by role, how many were published after the deadline, the status before and after, and each line of the `DOWNLOADED` section that matches no received file. It stops if:

- a file has no date in the notes (for example, a file that the notes don't list by its saved name): give one with `--date 'NAME=YYYY-MM-DD HH:MM'` (NAME is the file's name, or its path in the folder), or allow files without one with `--undated`;
- the notes have no `Source` or `Bid deadline` line, or the URL has no procedure ID: give `--url`, `--deadline` or `--procedure-id` (`--procedure-id ''` for a site without one, to store the files under `<control_id>/<host>/`);
- the files don't come from a platform, like the PPO's copies from its control files: give `--source` (like `--source ppo`), which becomes the row's `source` and its folder (`<control_id>/<source>/`), and keeps its `procedure_url`. Say where the files came from in `notes.txt`. For an e-Zamówienia row that lists the files, `fill` with `--folder` instead keeps their dates;
- the control already has a manual row: a new collection of it replaces that row only with `--replace`;
- the control has no row, as the spider skipped it (like a control without a notice number): give `--requests`, a CSV like the spider's `notice_numbers`, for its group and contract type.

A file that couldn't be collected is recorded without a path with `--missing 'NAME=YYYY-MM-DD'` (on `add` or `fill`), so that it counts as an unavailable key file. If its name isn't known, NAME is a description in square brackets and the date is empty, like `--missing '[SWZ]='`: its role comes from the description, and `fill` replaces the description with the received file's name (with `--alias 'RECEIVED=[SWZ]'`). Anything else that keeps a row from being complete, like an interim collection before the bid deadline, is described with `--unavailable-note` (`''` clears it). A zip without a single top folder needs `--control`. For a KIO case, `--appeals` takes a CSV with `control_id` and `appeal_filed_at` and prints how many of the files were published on or after the appeal, and how many of the store's other manual rows keep such files: check how those rows treat them before applying.

**Loose files, or PKP PLK's wrapper zips,** fill a row's documents that have no file (no `path`), matched by file name:

```
scrapy polandmanual fill poland_tender_documents KU_3_24 ~/Downloads/202611271845_Specyfikacja.zip ~/Downloads/"18. Wyjaśnienia treści SWZ nr 6.zip" --notes ~/Downloads/PLK_keyfiles_notes.zip
scrapy polandmanual fill poland_tender_documents KU_3_24 ~/Downloads/202611271845_Specyfikacja.zip ~/Downloads/"18. Wyjaśnienia treści SWZ nr 6.zip" --notes ~/Downloads/PLK_keyfiles_notes.zip --apply
```

Each member of a wrapper zip, and each other file as it is, fills the document without a file that has its name; if several do, the one whose listed size is the file's. `--alias 'RECEIVED=LISTED'` matches a file saved under another name, or a document without a file name (like a link to a web page) by its title, and `--unwrap` treats every zip as a wrapper. The file is stored in the folder of the row's `notes_path` (or `--folder`, under the control's folder), in the subfolder of the document's title. The document gets `path`, `size` and `file_name`, and loses `error`, `skipped` and `download_pending`. A file that matches no document, or several, stops the command. Notes files (in a wrapper zip, or given with `--notes`: a text file, or a zip whose `<control_id>/notes*.txt` members are taken) are copied beside the files, as `notes_keyfiles.txt`, or `notes_keyfiles_2.txt` if a different one exists; `--notes` can be given without files, to add revised notes. A crawled row becomes manual, so that a crawl doesn't replace it.

Then re-crawl the controls with `-a downloads=false` (and the `notice_numbers` CSV, `-a controls=<control_id>,...`), so that their rows take the procedure's notices and the deadlines they set, which the files collected by hand may not include (see [Output](#output)). Then [check the rows' procedures](#polandcheck) (`scrapy polandcheck procedures <store> <control_id>...`), and update the tasks' status in the hand collection CSV.

#### Ceding to a crawl

A crawl keeps a manual row's files, but records in `coverage.json`'s `manual_comparison` which files both have (by SHA-256) and which only one has; the crawled row is in the store's `runs/`. Keep the crawled row where it loses nothing: it has every manually collected file, and no information the manual row records is lost (like the reason a key file is missing, when the platform doesn't list it). Then:

```
scrapy polandmanual cede poland_tender_documents '20261128_*.jsonl' KU_3_24 KU_42_25
scrapy polandmanual cede poland_tender_documents '20261128_*.jsonl' KU_3_24 KU_42_25 --apply
```

replaces each manual row with the control's latest crawled row in the matching runs (`runs/<glob>`), leaving out crawls with `-a downloads=false`, after checking that it has the same group and every manually collected file (by SHA-256, leaving out notices' copies). A manually collected file also counts if it's a member of one of the crawl's archives (by size and CRC-32), like a platform's zip unpacked by hand, or if its title is given with `--except` (repeatable), like a hand-made transcript of the questions and answers. It prints the files the crawl adds, the status before and after, and the manual row's unavailable key files, to check that the crawled row records them too. It removes the controls from `manual_comparison`, with the same checks and copies as `add` and `fill`. [Check the rows' procedures](#polandcheck), note the change on the control's tasks in the hand collection CSV, then delete the manually collected copies (each identical to a stored file) and the notes and page text, which nothing reads.

### `polandcheck`

A row can hold the wrong procedure's documents: the spider finds a procedure on a platform by its reference number or title, which buyers reuse, and a person can pick the wrong one too. After a crawl or a hand collection, check that each row's documents are the procedure that its notices describe:

```
scrapy polandcheck procedures poland_tender_documents
scrapy polandcheck procedures poland_kio_tender_documents KIO_1979_25
```

For each row (or each given control), the command takes the reference numbers in its notices: a TED notice's internal identifier (BT-22, or `REFERENCE_NUMBER` before eForms), a BZP notice's *Numer referencyjny*, or else one in a notice copy's text. A lot's identifier is used only if the notice has no other, as it's often just *Część 1* (part 1). It then searches the text of the row's files published before the deadline, the SWZ first, up to 40 files of up to 100 MB each, converted by [nutcracker](https://github.com/open-contracting/nutcracker), with OCR if the text layer doesn't match (`--no-ocr` to skip it). A platform's copy of the notice counts as a match: the procedure published that notice, even with a mistyped reference.

The results are in the store's `procedure_check.json` (copied beside the manifest's copy), by control: `result` (`found`, `missing`, `no_reference` or `no_files`), `references`, the notices' `titles`, and for a match, the `file`, its `role` and whether it took `ocr`. A row is checked again only if its references or files changed, or with `--force`. Review the `missing` rows: a buyer can leave the reference out of every file, so compare the titles and dates too. nutcracker's caches go in `_nutcracker` beside the store (`--cache` to change it), as they hold every converted file's text. OCR needs Tesseract with the Polish model, and archives other than ZIP need 7-Zip (see nutcracker's documentation).

### `polandplatforms`

Counts the `poland` spider's controls (and KIO cases) by platform, to find platforms that are worth an adapter: the rows collected by hand (`collection: manual`) and crawled (whatever their status) in the stores under `FILES_STORE`, and, with `--tasks`, the controls with open tasks in a hand collection CSV. Each platform shows the spider's adapter for it, if any.

```
scrapy polandplatforms
scrapy polandplatforms --tasks hand_collection.csv
scrapy polandplatforms --stores poland_tender_documents --output platforms.csv
```

### `polandpzp`

Aggregates the distributions of articles of the Pzp (*Prawo zamówień publicznych*, the Public Procurement Law) from the latest `poland_kio_orzeczenia` and `poland_uzp_kontrole` crawls under `FILES_STORE`. Writes `pzp_article_counts.csv`, `pzp_subclause_counts.csv` and `uzp_category_breakdown.csv` to `polandpzp/` or `--output-dir`. When a `poland_cpv` crawl is also present, additionally writes `cpv_counts.csv` and `cpv_division_by_dimension.csv` (cross-tab of CPV, Common Procurement Vocabulary, division × the quality dimension of the OPZ, the description of what's procured, with three "simple-subset" filtered rows for divs 48/72/33).

```
scrapy polandpzp                                # latest crawls → CSVs in polandpzp/
scrapy polandpzp --output-dir ./out
scrapy polandpzp --kio-crawl 20260603_142206    # specific crawl dirs (also --uzp-crawl, --cpv-crawl)
```

### `polanduzpreparse`

Parses a `poland_uzp_wyniki_kontroli` crawl's saved PDFs, texts and notices again, without downloading anything, and rewrites its `files.json`, `controls.json` and `controls.csv`. Use it after changing the spider's parsing. `--ocr` OCRs the first pages of a result whose header table isn't in its text, as `-a ocr=true` does.

```
scrapy polanduzpreparse 20261115_000800 --ocr
```
