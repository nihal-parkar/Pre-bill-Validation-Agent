"""Extraction cache + upload validation. Azure clients are replaced by fakes: no network, no billing."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from document_intelligence.cache import ExtractionCache
from document_intelligence.config import AzureSettings
from document_intelligence.extraction import AzureDocumentExtractor
from document_intelligence.upload_validation import UploadRejected, validate_pdf

CERT = ("Certificate ID: CERT-1\nPO: PO-100\nCustomer: Acme\nAcceptance Date: 2026-01-02\n"
        "Accepted items:\nAuthorized Signatory: A. Person - Authorized Signatory").splitlines()
PDF = b"%PDF-1.4\n" + b"body-one\n" + b"%%EOF\n"
PDF2 = b"%PDF-1.4\n" + b"body-two\n" + b"%%EOF\n"


def fake_result(lines=CERT):
    return SimpleNamespace(pages=[SimpleNamespace(words=[], lines=[SimpleNamespace(content=t, spans=[]) for t in lines])],
                           content="\n".join(lines))


def make_extractor(tmp_path, result=None, error=None):
    settings = AzureSettings("https://di.example", "k", "UseDevelopmentStorage=true", "c")
    with patch("document_intelligence.extraction.BlobServiceClient"), \
            patch("document_intelligence.extraction.DocumentIntelligenceClient") as di:
        cache = ExtractionCache(tmp_path / "t.db")
        extractor = AzureDocumentExtractor(settings, cache=cache)
    poller = MagicMock()
    poller.result.return_value = result or fake_result()
    di_instance = extractor._document_client
    di_instance.begin_analyze_document = MagicMock(side_effect=error, return_value=poller)
    return extractor, cache, di_instance.begin_analyze_document


def test_first_upload_extracts_and_identical_reuses(tmp_path):
    ex, cache, azure = make_extractor(tmp_path)
    first = ex.analyze_bytes(PDF, "a.pdf", "acceptance_certificate")
    second = ex.analyze_bytes(PDF, "other-name.pdf", "acceptance_certificate")
    assert azure.call_count == 1
    assert first.model_dump() == second.model_dump() | {"blob_name": "a.pdf"} or first.fields == second.fields
    stats = cache.stats()
    assert (stats["cache_misses"], stats["cache_hits"], stats["di_api_calls"], stats["stored_extractions"]) == (1, 1, 1, 1)


def test_changed_pdf_is_extracted_again(tmp_path):
    ex, cache, azure = make_extractor(tmp_path)
    ex.analyze_bytes(PDF, "a.pdf", "acceptance_certificate")
    ex.analyze_bytes(PDF2, "a.pdf", "acceptance_certificate")
    assert azure.call_count == 2 and cache.stats()["stored_extractions"] == 2


def test_version_change_invalidates_cache(tmp_path):
    ex, cache, azure = make_extractor(tmp_path)
    ex.analyze_bytes(PDF, "a.pdf", "acceptance_certificate")
    ex.extractor_version = "2"
    ex.analyze_bytes(PDF, "a.pdf", "acceptance_certificate")
    assert azure.call_count == 2


def test_failed_and_unreadable_extractions_are_not_cached(tmp_path):
    ex, cache, azure = make_extractor(tmp_path, error=RuntimeError("azure down"))
    with pytest.raises(RuntimeError):
        ex.analyze_bytes(PDF, "a.pdf", "acceptance_certificate")
    assert cache.stats()["stored_extractions"] == 0 and cache.stats()["extraction_failures"] == 1
    ex2, cache2, azure2 = make_extractor(tmp_path / "b", result=fake_result([]))
    response = ex2.analyze_bytes(PDF, "a.pdf", "acceptance_certificate")
    assert response.status == "unreadable" and cache2.stats()["stored_extractions"] == 0
    ex2.analyze_bytes(PDF, "a.pdf", "acceptance_certificate")
    assert azure2.call_count == 2  # not cached, so Azure is asked again


def test_concurrent_duplicate_uploads_call_azure_once(tmp_path):
    ex, cache, azure = make_extractor(tmp_path)
    results = []
    threads = [threading.Thread(target=lambda: results.append(
        ex.analyze_bytes(PDF, "a.pdf", "acceptance_certificate").status)) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert azure.call_count == 1 and len(set(results)) == 1 and cache.stats()["stored_extractions"] == 1


def test_field_extraction_reruns_on_cached_ocr(tmp_path):
    """Cached data is raw OCR lines; fields are recomputed each time, not frozen."""
    ex, cache, _ = make_extractor(tmp_path)
    ex.analyze_bytes(PDF, "a.pdf", "acceptance_certificate")
    with patch("document_intelligence.extraction._load_customer_ids_by_name", return_value={"acme": {"CUST-9"}}):
        again = ex.analyze_bytes(PDF, "a.pdf", "acceptance_certificate")
    assert again.fields.customer_id.value == "CUST-9"


@pytest.mark.parametrize("data,name,code", [
    (b"", "a.pdf", "empty_document"),
    (b"hello", "a.pdf", "not_a_pdf"),
    (PDF, "a.exe", "bad_extension"),
    (b"%PDF-1.4\nno end marker", "a.pdf", "malformed_pdf"),
    (b"%PDF-1.4\n/OpenAction << /S /JavaScript >>\n%%EOF", "a.pdf", "suspicious_content"),
    (PDF + b"x" * 100, "a.pdf", "too_large"),
])
def test_invalid_uploads_rejected(data, name, code):
    with pytest.raises(UploadRejected) as caught:
        validate_pdf(data, name, max_bytes=len(PDF) + 10 if code == "too_large" else 10_000)
    assert caught.value.code == code


def test_valid_upload_hash_and_filename_sanitised():
    v = validate_pdf(PDF, "../../etc/pass wd.pdf")
    assert len(v.sha256) == 64 and "/" not in v.filename and v.filename.endswith(".pdf")


def test_invalid_upload_never_reaches_azure(tmp_path):
    ex, cache, azure = make_extractor(tmp_path)
    response = ex.analyze_bytes(b"not a pdf", "a.pdf", "acceptance_certificate")
    assert response.status == "unreadable" and azure.call_count == 0
