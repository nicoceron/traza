"""Strict HTML rendering and bounded, fetch-free WeasyPrint PDF rendering."""

from __future__ import annotations

import hashlib
import multiprocessing
import os
import queue
import re
import resource
import sys
import tempfile
from pathlib import Path
from typing import Any

from jinja2 import StrictUndefined, nodes
from jinja2.sandbox import SandboxedEnvironment

from cpdi_contracts import DependencyUnavailable, PolicyRejected, ReportInput, ResourceLimitExceeded
from cpdi_reports.models import LoadedReportTemplate, RenderedHtml, RenderedPdf

PROHIBITED_HTML = re.compile(
    r"<(?:base|embed|iframe|link|object|script)\b|\bsrcset\s*=|@import\b|url\s*\(",
    re.IGNORECASE,
)
PROHIBITED_URL = re.compile(r"(?:https?|ftp|file|data|javascript):|//", re.IGNORECASE)


class _ClosedSandbox(SandboxedEnvironment):
    def is_safe_attribute(self, obj: Any, attr: str, value: Any) -> bool:
        del obj, attr, value
        return False

    def is_safe_callable(self, obj: Any) -> bool:
        del obj
        return False


class JinjaReportRenderer:
    def __init__(self, *, max_html_bytes: int = 2_000_000) -> None:
        self._max_html_bytes = max_html_bytes

    def render(self, report_input: ReportInput, template: LoadedReportTemplate) -> RenderedHtml:
        if report_input.template_code != template.definition.template_code or (
            report_input.template_version != template.definition.template_version
        ):
            raise PolicyRejected(
                "Report input does not match the template.", code="REPORT_TEMPLATE_MISMATCH"
            )
        if report_input.template_hash.hex_digest != template.composite_hash:
            raise PolicyRejected(
                "Report input template hash is invalid.", code="REPORT_TEMPLATE_HASH_MISMATCH"
            )
        source = template.source
        if PROHIBITED_HTML.search(source) or PROHIBITED_URL.search(source):
            raise PolicyRejected(
                "Report template contains an external-resource construct.",
                code="REPORT_TEMPLATE_EXTERNAL_RESOURCE",
            )
        environment = _ClosedSandbox(
            autoescape=True,
            undefined=StrictUndefined,
            auto_reload=False,
            cache_size=0,
        )
        environment.globals.clear()
        environment.filters.clear()
        environment.tests.clear()
        ast = environment.parse(source)
        prohibited_nodes = (
            nodes.Call,
            nodes.Extends,
            nodes.FromImport,
            nodes.Import,
            nodes.Include,
            nodes.Macro,
            nodes.Block,
            nodes.Assign,
            nodes.AssignBlock,
            nodes.FilterBlock,
        )
        if any(ast.find_all(prohibited_nodes)):
            raise PolicyRejected(
                "Report template contains executable or compositional instructions.",
                code="REPORT_TEMPLATE_UNSAFE_SYNTAX",
            )
        payload = report_input.model_dump(mode="json")
        try:
            text = environment.from_string(source).render(report=payload)
        except Exception:
            raise PolicyRejected(
                "Report template rendering failed.", code="REPORT_TEMPLATE_RENDER_FAILED"
            ) from None
        content = text.encode("utf-8")
        if len(content) > self._max_html_bytes:
            raise ResourceLimitExceeded(
                "Rendered HTML exceeds the configured limit.", code="REPORT_HTML_TOO_LARGE"
            )
        return RenderedHtml(content=content, sha256=hashlib.sha256(content).hexdigest())


def _pdf_worker(
    html: bytes,
    output_path: str,
    max_memory_bytes: int,
    max_cpu_seconds: int,
    result_queue: multiprocessing.Queue[Any],
) -> None:
    font_cache: tempfile.TemporaryDirectory[str] | None = None
    try:
        diagnostics: list[str] = []
        if hasattr(resource, "RLIMIT_AS"):
            _, hard_memory = resource.getrlimit(resource.RLIMIT_AS)
            soft_memory = (
                max_memory_bytes
                if hard_memory == resource.RLIM_INFINITY
                else min(max_memory_bytes, hard_memory)
            )
            try:
                resource.setrlimit(resource.RLIMIT_AS, (soft_memory, hard_memory))
            except (OSError, ValueError):
                if sys.platform != "darwin":
                    raise
                diagnostics.append("RLIMIT_AS_UNAVAILABLE_ON_DARWIN")
        if hasattr(resource, "RLIMIT_CPU"):
            _, hard_cpu = resource.getrlimit(resource.RLIMIT_CPU)
            soft_cpu = (
                max_cpu_seconds
                if hard_cpu == resource.RLIM_INFINITY
                else min(max_cpu_seconds, hard_cpu)
            )
            resource.setrlimit(resource.RLIMIT_CPU, (soft_cpu, hard_cpu))
        font_cache = tempfile.TemporaryDirectory(
            prefix=".cpdi-font-cache-", dir=str(Path(output_path).parent)
        )
        os.environ.clear()
        os.environ["HOME"] = font_cache.name
        os.environ["LANG"] = "C.UTF-8"
        os.environ["XDG_CACHE_HOME"] = font_cache.name
        from weasyprint import HTML
        from weasyprint.urls import FatalURLFetchingError

        def deny_fetch(url: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
            del url, args, kwargs
            raise FatalURLFetchingError("REPORT_EXTERNAL_FETCH_FORBIDDEN")

        document = HTML(
            string=html.decode("utf-8"),
            base_url=None,
            url_fetcher=deny_fetch,
            media_type="print",
        ).render()
        document.write_pdf(
            output_path,
            full_fonts=True,
            pdf_identifier=hashlib.sha256(html).digest(),
        )
        result_queue.put(
            {
                "ok": True,
                "page_count": len(document.pages),
                "diagnostics": diagnostics,
            }
        )
    except BaseException as error:
        result_queue.put({"ok": False, "error": type(error).__name__})
    finally:
        if font_cache is not None:
            font_cache.cleanup()


class PdfRenderer:
    def __init__(
        self,
        *,
        timeout_seconds: float = 90.0,
        max_memory_bytes: int = 1_073_741_824,
        max_cpu_seconds: int = 60,
        max_pdf_bytes: int = 25_000_000,
    ) -> None:
        # Bounds still stop runaway layouts, but must admit the largest declared report:
        # a complete DANE profile derivative (386 KB of HTML) used 20.8 CPU seconds and
        # 564 MB on the Pegasus pilot host, where the API container also runs at 0.75 CPU.
        if timeout_seconds <= 0 or max_memory_bytes < 256_000_000 or max_cpu_seconds < 1:
            raise ValueError("REPORT_PDF_LIMIT_INVALID")
        self._timeout = timeout_seconds
        self._memory = max_memory_bytes
        self._cpu = max_cpu_seconds
        self._max_pdf = max_pdf_bytes

    def render(self, html: RenderedHtml, workspace: Path) -> RenderedPdf:
        workspace = Path(workspace).resolve(strict=False)
        workspace.mkdir(parents=True, exist_ok=True)
        if workspace.is_symlink() or not workspace.is_dir():
            raise PolicyRejected("PDF workspace is invalid.", code="REPORT_WORKSPACE_INVALID")
        output = workspace / f"{html.sha256}.pdf"
        process: Any | None = None
        result_queue: Any | None = None
        started = False
        try:
            context = multiprocessing.get_context("spawn")
            result_queue = context.Queue(maxsize=1)
            process = context.Process(
                target=_pdf_worker,
                args=(html.content, str(output), self._memory, self._cpu, result_queue),
                daemon=True,
            )
            process.start()
            started = True
            process.join(self._timeout)
            if process.is_alive():
                process.terminate()
                process.join(2)
                if process.is_alive():
                    process.kill()
                    process.join(2)
                raise ResourceLimitExceeded(
                    "PDF rendering exceeded the time limit.", code="REPORT_PDF_TIMEOUT"
                )
            try:
                result = result_queue.get(timeout=1)
            except queue.Empty:
                raise DependencyUnavailable(
                    "PDF renderer did not return diagnostics.", code="REPORT_PDF_WORKER_FAILED"
                ) from None
            if not result.get("ok"):
                raise PolicyRejected(
                    "PDF rendering failed safely.", code="REPORT_PDF_RENDER_FAILED"
                )
            if not output.is_file() or output.is_symlink():
                raise DependencyUnavailable(
                    "PDF renderer did not produce an artifact.", code="REPORT_PDF_MISSING"
                )
            content = output.read_bytes()
            if len(content) > self._max_pdf:
                raise ResourceLimitExceeded(
                    "Rendered PDF exceeds the configured limit.", code="REPORT_PDF_TOO_LARGE"
                )
            if not content.startswith(b"%PDF-") or b"%%EOF" not in content[-1024:]:
                raise PolicyRejected("Rendered PDF is invalid.", code="REPORT_PDF_INVALID")
            return RenderedPdf(
                content=content,
                sha256=hashlib.sha256(content).hexdigest(),
                page_count=int(result["page_count"]),
                diagnostics=tuple(str(item) for item in result.get("diagnostics", [])),
            )
        finally:
            if process is not None and started:
                if process.is_alive():
                    process.terminate()
                    process.join(2)
                    if process.is_alive():
                        process.kill()
                        process.join(2)
            if result_queue is not None:
                result_queue.close()
            if output.is_file() or output.is_symlink():
                output.unlink(missing_ok=True)


__all__ = ["JinjaReportRenderer", "PdfRenderer"]
