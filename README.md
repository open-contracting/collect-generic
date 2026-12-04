# Collect Generic

Scrapy spiders and commands that collect procurement data and tender documents.

## Setup

Install the requirements, with Python 3.14:

```
pip install -r requirements.txt
```

Run a spider with `scrapy crawl <spider>` and a command with `scrapy <command>`, from the repository's root. Files are written under `data/`, or the directory in the `FILES_STORE` environment variable.

## Spiders

From Poland (see [docs/poland.md](docs/poland.md)):

- [`poland`](docs/poland.md#poland): the tender documents and notices of procedures on e-Zamówienia and other platforms, for given controls by the Public Procurement Office (UZP) and rulings by the National Appeal Chamber (KIO), or by publication date.
- [`poland_kio_orzeczenia`](docs/poland.md#poland_kio_orzeczenia): KIO's rulings.
- [`poland_uzp_kontrole`](docs/poland.md#poland_uzp_kontrole): UZP's findings, by violation category.
- [`poland_uzp_wyniki_kontroli`](docs/poland.md#poland_uzp_wyniki_kontroli): UZP's control results, with their header fields and breached articles.
- [`poland_cpv`](docs/poland.md#poland_cpv): the CPV codes of the procedures in KIO's rulings and UZP's findings.

## Commands

- [`polandmanual`](docs/hand_collection.md#polandmanual): adds hand-collected files to a store. Hand collection is in [docs/hand_collection.md](docs/hand_collection.md).
- [`polandcheck`](docs/poland.md#polandcheck): checks that a store's rows hold their procedures' documents.
- [`polandplatforms`](docs/poland.md#polandplatforms): counts controls by platform.
- [`polandpzp`](docs/poland.md#polandpzp): counts the Public Procurement Law's articles cited in KIO's rulings and UZP's findings, and CPV codes.
- [`polanduzpreparse`](docs/poland.md#polanduzpreparse): parses a `poland_uzp_wyniki_kontroli` crawl's saved files again.

## Contributing

See [docs/contributing.md](docs/contributing.md). Removed spiders are listed in [HISTORY.md](HISTORY.md).
