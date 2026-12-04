# Hand collection

Files that the `poland` spider can't collect are collected by hand, in a browser, and added to the store with [`scrapy polandmanual`](README.md#polandmanual). Prefer a crawl, which others can repeat: collect by hand only when no adapter can, or for a platform that few controls use.

## The queue

The tasks are in a hand collection CSV, one row per task (a control can have several), with:

- `priority`: a number, lowest first, and its category, like `3 test negative` or `9 files not collected, lowest (design documentation, bills of quantities, other technical files)`.
- `control_id`, `labels` (the case's labels and splits, then what's missing, like `key files: PFU`) and `status` (the row's status in the store, at the time).
- `what_to_collect`: the files, each with its size and publication date, and how to get them. A done task says so, like "Superseded on 2026-11-28: a crawl has every file collected here". Checks that found nothing are recorded at its start, like "Checked on 2026-12-03: …".
- `procedure_url`, `notice_ids` and the case's `authority` and `subject`.

Parse it as CSV: fields are quoted and contain commas. Work from the top, and skip rows marked `complete`.

To let a browser agent read the queue, serve a copy over HTTP, so that it never reads a half-written file, from a folder that holds nothing else: `python3 -I -m http.server 8765 --bind 127.0.0.1` serves it at `http://127.0.0.1:8765/hand_collection.csv`, on this machine only. Copy the CSV there again after changing it. A browser downloads the CSV when it's opened directly: open `http://127.0.0.1:8765/` and `fetch()` the CSV from that page instead.

## What to collect

- **The files published before the bid deadline.** Use the final deadline, after every change, and give its source: the queue's deadline can be the original one, which changes have moved (often more than once). If a page gives dates without times, say so, and leave out files dated on the deadline's day.
- **KIO cases.** For a KIO case, mark files published after the appeal `[after appeal]`, and date the appeal from the appeal's own files, not from other sources.
- **Key files.** A row is complete only when every key file is stored: the SWZ and its forms, the OPZ or PFU, the technical specifications (STWiORB, ST), the pricing forms (formularz cenowy, RCO), the contract terms, and every change and round of answers.
- **Drawings, design documentation and bills of quantities** aren't key files. The queue's row says whether a case needs them.
- **Files that can't be collected**, like a file over a size limit or one whose download keeps failing, are listed under `SKIPPED` with their size, publication date and reason, so that they can be recorded as missing (`polandmanual add --missing`) and collected later.
- **File names.** Keep the platform's names. On macOS, names that differ only in letter case overwrite each other, so add the publication date to the later one, like `Name (YYYY-MM-DD).ext`.
- **Assumptions.** Mark anything that isn't sourced with `ASSUMPTION`. A procedure matched by buyer, subject and dates, rather than by notice or reference number, is "probable".
- **Bot checks and CAPTCHAs** are never bypassed: a person clicks through them, or the file isn't collected.

## What to deliver

- **A control's folder**, zipped as `<control_id>.zip` with one `<control_id>/` folder inside. It holds the files, in subfolders as on the platform, a `notes.txt` and, ideally, a `page.txt` (the text of the procedure's page). `notes.txt` has:
  - the procedure's identification: buyer, reference number, notice, and a `Source:` or `Source URL:` line with the procedure's URL;
  - a `Bid deadline...: YYYY-MM-DD HH:MM` line, in Polish time, with its source (other text can follow the date);
  - the date collected;
  - a `DOWNLOADED` section, with a line per file that gives its publication date and name, in any of the formats used so far, like `- 2022-04-27 [Zmiana SWZ nr 11] Załącznik nr 10.docx (0.02 MB)`, `2026-08-18 12:07 | SWZ.pdf | 463.83 KB | Proceeding` or `- SWZ.pdf (2025-04-11 08:13:00, procedure attachment, 326 KB)`. A date is `YYYY-MM-DD` or `DD.MM.YYYY`, with an optional time. The section ends at a heading line: `SKIPPED`, `NOT …`, `NOTES`, `MISSING`, `INCOMPLETE` or `FAILED`;
  - a `SKIPPED` section, with each file not collected and why, and a `NOTES` section, for people to read.
- **A large folder** can be split into `<control_id>_part1.zip`, `_part2.zip` and so on, each with the same `<control_id>/` folder inside; `notes.txt` and `page.txt` go in the last part. A split archive (like `.part1.rar`, `.part2.rar`) can span parts: say so in the notes. `polandmanual add` takes the parts together.
- **Large files** that the browser saves directly, with the platform's file names, beside the zips. The notes list them, and their sizes are checked against the platform's. `polandmanual add` takes them after the zips, and adds them at the folder's top.
- **PKP PLK's wrapper zips.** PKP PLK's platform (`platformazakupowa.plk-sa.pl`) wraps each download in a zip named `YYYYMMDDHHMM_Specyfikacja.zip` or `YYYYMMDDHHMM_Dokumenty.zip` (`… (1).zip` if repeated), whose members are the platform's files. They come without notes; a separate notes zip (`<control_id>/notes_*.txt`) says which files are in which, in the order they were downloaded.
- **A top-up** of a row already added: the new files, and a small zip with the notes.

## Platforms

### platformazakupowa.pl

Procedures are at `/transakcja/{id}`, and files at `/file/get_new/{hash}`. Its terms don't allow automated downloads: collect by hand only.

- **Rate limit.** Download slowly, 7–12 seconds between files.
- **Block page.** A blocked download returns a one-page PDF of exactly 104,064 bytes ("Wykryto nietypowy lub niezgodny z prawem ruch…"), whatever the file's name. Check every file; after a block, pause 10 minutes and retry. `polandmanual` refuses a file of that size from this platform.
- **A buyer's procedures** are listed by `/pn/{profile}/proceedings/ajax?status=active|ended|closed|canceled&query=…`. Old procedures are sometimes under `closed`, and some buyers' profiles don't list old procedures at all.
- **Files over about 100 MB** can't be block-checked in the page: save them directly, and compare their sizes with the platform's. A saved file of exactly 104,064 bytes is the block page.

### PKP PLK (platformazakupowa.plk-sa.pl, Marketplanet)

Procedures are at `/app/demand/notice/public/{id}/details`, and folders at `?folder={code}`.

- **Downloads.** Tick the files' checkboxes (`tr[class*=fileDataRow] input[type=checkbox]`), then click the **Pobierz** button that follows the ticked rows (a page has several tables, like "Dokumenty", "Ogłoszenia o zmianie…" and "Dokumenty udostępnione"). The platform returns a generic wrapper zip, so record which files were in each download, in order.
- **Leave the tab alone** until the download starts, about 1.5 seconds per MB plus 30 seconds: navigating or clicking earlier silently cancels a large download. Keep each download to 150 MB or less, and download a file over 100 MB on its own.
- **Files over 200 MB** rarely download. After two failures, record them as not collected.

### e-Zamówienia

- **Documents.** `/mp-readmodels/api/Search/GetTenderDocuments?tenderId=ocds-148610-…` and `GetTender?id=…`.
- **Deleted documents.** After a procedure ends, the platform often marks every document "DeletedAutomatically".
- **Links.** Some documents are links to the buyer's own servers (a `url`, and no file name), which can still work: for example, PZDW's ownCloud shares, at `https://…/s/{token}/download`. Check them before giving up.
- **IDs.** TED's ContractFolderID usually isn't the e-Zamówienia ID; the buyer's BIP often links the `ocds-148610-…` ID.
- **Search.** `SearchTenders` takes `title=` and `bzpNumber=`, as its form sends them, and ignores `SearchPhrase`. It often misses older and above-threshold procedures.

### eB2B (\*.eb2b.com.pl)

Used by COAR (`zamowienia.`), BGK, GDDKiA, PKP Intercity, NASK, Łódzkie Inwestycje (`li.`) and ZDW Łódź, and under other hosts by PSE (`przetargi.pse.pl`), KRUS, the Ministry of Justice and PSG (`zamowienia.psgaz.pl`). The `poland` spider has an adapter for it (not for PSG's host); collect by hand only what the spider can't.

- **Public lists.** `/auction/public-opening/list?page=1&start=0&limit=3000` and `/auction/result-publication/list?…` give each procedure's auction ID, number and name.
- **Public or archived.** A procedure is public if the public-opening list has it with `"is_public":true`. An archived one needs a login. The preview page, `/open-preview-auction.html/{auction_id}`, isn't a reliable test: it says "Awarding procedure not found" for an archived procedure on most sites, but on PSG's it says "Brak dostępu / Nie jesteś zalogowany" (no access, not logged in) even for a public one.
- **Attachments.** `/auction/auction/list-attachment?id={auction_id}` lists a public procedure's files, even when its preview page asks for a login, and `/auction/auction/download-attachment/id/{id}` downloads one. On PSG's site, the list's names have no extension (add the `extension` field's), and its `deleted=0|1` parameter makes no difference.

### Port Gdańsk (przetargi.portgdansk.pl)

Current procedures are at `przetargi.php?id={n}`, and the archive at `/zmpg-sa/zamowienia-archiwum?from={N}`, 16 per page, newest first. Pages give dates only, and files download from `downloadn.php?did=`.

### bip.erzeszow.pl (Rzeszów)

Finished procedures are listed at `…-zakonczone.html?strona={N}`. The BIP's search doesn't find reference numbers, but the list shows subjects.

### Others

- **e-ProPublico.** Documents at `/Ogloszenia/DokumentyZamowienia?przetargId=`; dates are days only.
- **JOSEPHINE.** `/pl/tender/{id}/summary`. The TED notice's XML may name the right tender.
- **EFO** (JSW, COIG). `/inquiries?t=2`.
- **jsw.pl.** The page's base URL breaks its download links: use `/dla-kontrahentow/przetargi/pobierz.php`.
- **TED.** `https://ted.europa.eu/en/notice/{number}/xml` gives a notice's reference number, bid deadline and platform URLs.

## Sites that block traffic from outside the EU

Some sites time out from outside the EU, but load from inside it (as of 2026-12-03):

- `zamowienia.psgaz.pl` (PSG's eB2B);
- `przetargi.portgdansk.pl` (Port Gdańsk);
- `bip.erzeszow.pl` (Rzeszów);
- `bip-swkswl.podlaskie.eu` and `szpital-lomza.pl` (the Łomża hospital).

Before recording a site as unreachable, try it from a server in the EU, through an SSH SOCKS proxy, `ssh -N -D 1080 <server>`:

- **Command line:** `curl --socks5-hostname 127.0.0.1:1080 <url>`, which also resolves names through the proxy.
- **Browser:** on macOS, turn on the system-wide SOCKS proxy (System Settings → Network → (the network) → Proxies), `127.0.0.1` port `1080`. Then all browsing goes through the server, so turn it off when done, and keep the proxy open until direct downloads finish. A browser started with `--proxy-server="socks5://127.0.0.1:1080"` works too, but in a separate profile, without the extensions of your usual one.

Say in the notes that the files were collected this way.

## Unreachable or closed

As of 2026-12-03:

- **Unreachable from the EU too:** `dsdik.pl`, `dsdik.wroclaw.pl` and ZIM Łódź's BIP (`zim.lodz.bip-e.pl`). ZIM's archive is on Miejskie Centrum Inwestycji's site (`mci.uml.lodz.pl`), which loads, but has a CAPTCHA and blocks some 7z files with a firewall page.
- **Closed:** UZP's miniPortal, and COAR's old platform, `zamowienia.gov.pl` (use `zamowienia.eb2b.com.pl`).
- **Not tried from the EU:** `dzp.pwr.edu.pl` (under maintenance on 2026-11-27) and Wody Polskie's platform.

A site can also be down for a while: `bip.podkarpackie.pl` didn't load in late November, and loads from anywhere now.
