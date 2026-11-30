__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-11-29"

import base64
import json
import re
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlparse

import scrapy

from generic_scrapy.poland.common import UNSAFE_FILENAME_RE, alphanumeric, parse_datetime, write_bytes
from generic_scrapy.poland.names import role

# Buyers' instances of ZETO's Platforma Zamówień Publicznych (PZP).
ZETO_HOSTS = ("zamowienia.olsztyn.eu", "przetargi.lubelskie.straz.gov.pl")
ZETO_OFFER_RE = re.compile(r"#/offer/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")
# The longest title search.
ZETO_QUERY_LENGTH = 60
# The platform's public API, as its app (dist/app.js) calls it, under <origin>/api/:
# - Offers/<id>/Offers: the procedure, with its attachments, whose "hash" is the file's SHA-256 (base64).
# - Offers/<id>/Attachments/<attachmentUuid>: an attachment's file.
# - Offers/<id>/Units/<unitUuid>/Questions: the questions, each with its answers and attachments. An attachment
#   with isPublic false (like a bidder's letter of questions) isn't published: without a login, its download
#   fails (HTTP 500). The spider lists it by name, and it isn't collected by hand either, as the buyer's answers
#   are public (as text, or as files among the procedure's attachments).
# - Offers/<id>/AllAttachments: every attachment in one ZIP file.
# Agreements, Messages, Negotiations and PermissionApplications need a login. They are exchanges between the buyer and
# a bidder, not documents published to everyone, so the spider doesn't use them.


def zeto_datetime(value):
    """Parse the API's local time, like ``2025-02-19T08:25:27.6798724``."""
    return parse_datetime(value[:16].replace("T", " ")) if value else None


class ZetoMixin:
    """
    Collect procedures' files from buyers' ZETO PZP platforms, for the Poland spider.

    The pages are a JavaScript app over a JSON API, which serves public procedures without a login. From the home page,
    the procedure is found by searching the procedures' names for the notice's title, accepting those whose number is
    the reference number. The procedure is ``/api/Offers/<uuid>/Offers``, which lists each attachment's SHA-256 (in
    base64); an attachment, ``/api/Offers/<uuid>/Attachments/<attachmentUuid>``; the questions,
    ``/api/Offers/<uuid>/Units/<unitUuid>/Questions``.
    """

    async def collect_zeto(self, url, references, directory, notice=None):
        """Find the procedure on ZETO PZP and download its files. Return its URLs, deadline and files."""
        origin = "{0.scheme}://{0.netloc}".format(urlparse(url))
        if match := ZETO_OFFER_RE.search(url):
            ids = [match.group(1)]
        else:
            if not references:
                return {"error": "no reference number to find the procedure on the platform"}
            ids = await self.zeto_search(origin, references, (notice or {}).get("title"))
            if not ids:
                return {"error": f"no procedure {' or '.join(references)} on the platform"}

        result = {"urls": [], "documents": [], "deadline": None}
        files = []
        for procedure_id in ids:
            response = await self.fetch(f"{origin}/api/Offers/{procedure_id}/Offers")
            if response.status != HTTPStatus.OK:
                result["error"] = f"procedure unavailable (HTTP {response.status})"
                continue
            procedure = json.loads(response.body)
            subdirectory = f"zeto-{procedure_id}"
            write_bytes(directory / subdirectory / "procedure.json", response.body)
            result["urls"].append(f"{origin}/#/offer/{procedure_id}")
            if deadline := zeto_datetime(procedure.get("offersDate")):
                result["deadline"] = max(filter(None, [result["deadline"], deadline]))
            for attachment in procedure.get("attachments") or []:
                name = attachment["name"]
                published = zeto_datetime(attachment.get("addedDate"))
                entry = {
                    "path": None,
                    "url": f"{origin}/api/Offers/{procedure_id}/Attachments/{attachment['attachmentUuid']}",
                    "title": name,
                    "file_name": name,
                    "size": attachment.get("size"),
                    "published_at": published.isoformat() if published else None,
                    "role": role(name),
                    "superseded": False,
                    "state": None,
                }
                stem = UNSAFE_FILENAME_RE.sub("_", f"{attachment['attachmentUuid']}__{name}")
                path = Path(subdirectory, "attachments", stem)
                meta = {"dont_cache": True}
                if attachment.get("hash"):
                    meta["remote_sha256"] = base64.b64decode(attachment["hash"]).hex()
                files.append((entry, path, scrapy.Request(entry["url"], meta=meta, dont_filter=True)))
                result["documents"].append(entry)
            if unit := procedure.get("unitUuid"):
                questions = await self.zeto_questions(origin, procedure_id, unit, directory, subdirectory)
                result["documents"].extend(questions)
        await self.download_files(directory, files)
        return result

    async def zeto_questions(self, origin, procedure_id, unit, directory, subdirectory):
        """Save the procedure's questions and answers, each as a text document. Return their documents."""
        response = await self.fetch(f"{origin}/api/Offers/{procedure_id}/Units/{unit}/Questions")
        if response.status != HTTPStatus.OK:
            self.logger.warning("ZETO PZP questions unavailable (HTTP %s): %s", response.status, procedure_id)
            return []
        write_bytes(directory / subdirectory / "questions.json", response.body)
        documents = []
        for question in json.loads(response.body) or []:
            answers = question.get("answers") or []
            dates = [d for answer in answers if (d := zeto_datetime(answer.get("answerDate")))]
            body = zeto_question_text(question).encode()
            path = Path(subdirectory, "questions", f"{question['uuid']}.txt")
            write_bytes(directory / path, body)
            documents.append(
                {
                    "path": str(Path(directory.name, path)),
                    "url": None,
                    "title": f"Pytania i odpowiedzi / {question.get('title') or ''}".rstrip(" /"),
                    "file_name": path.name,
                    "size": len(body),
                    "published_at": max(dates).isoformat() if dates else None,
                    "role": "qa",
                    "superseded": False,
                    "state": "Pytania i odpowiedzi",
                }
            )
        return documents

    async def zeto_search(self, origin, references, title):
        """Return the IDs of the procedures whose number is one of ``references``, among those matching the title."""
        if not title:
            return []
        # The search matches procedures' names, not numbers, so search the title's longest run of words.
        words = max(re.split(r"[^\w\s-]+", title), key=len).strip()[:ZETO_QUERY_LENGTH].rsplit(" ", 1)[0]
        request = scrapy.Request(
            f"{origin}/api/Offers",
            method="POST",
            body=json.dumps({"pageNumber": 0, "searchText": words}),
            headers={"Content-Type": "application/json"},
            meta={"dont_cache": True},
            dont_filter=True,
        )
        response = await self.fetch(request)
        if response.status != HTTPStatus.OK:
            self.logger.warning("ZETO PZP search failed (HTTP %s): %s", response.status, origin)
            return []
        expected = {alphanumeric(reference) for reference in references}
        return [
            item["uuid"]
            for item in json.loads(response.body).get("items") or []
            if alphanumeric(item.get("number")) in expected
        ]


def zeto_question_text(question):
    """Return a question, its answers and its attachments' names, as text."""
    paragraphs = [
        f"Data pytania:\n{question.get('askDate') or ''}",
        f"Temat:\n{question.get('title') or ''}",
        f"Treść:\n{question.get('question') or ''}",
    ]
    for answer in question.get("answers") or []:
        paragraphs.append(f"Data udzielenia odpowiedzi:\n{answer.get('answerDate') or ''}")
        paragraphs.append(f"Treść odpowiedzi:\n{answer.get('answer') or ''}")
    for key, label in (("attachments", "Załączniki do pytania"), ("attachmentsToAnswer", "Załączniki do odpowiedzi")):
        if names := [a["name"] + ("" if a.get("isPublic") else " (niepubliczny)") for a in question.get(key) or []]:
            paragraphs.append(f"{label}:\n" + "\n".join(names))
    return "\n\n".join(paragraphs) + "\n"
