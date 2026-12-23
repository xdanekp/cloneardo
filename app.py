from __future__ import annotations

import os
import io
import json
from itertools import chain
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
import re
import random
import time

from usage import record_upload, make_receipt, opaque_id, start_receipt_replay

from flask import Flask, abort, jsonify, redirect, render_template, request, send_from_directory, url_for
from werkzeug.exceptions import HTTPException, BadRequest

try:
    from Bio.Align import PairwiseAligner
except ImportError as exc:
    PairwiseAligner = None
    ALIGNER_IMPORT_ERROR = exc
else:
    ALIGNER_IMPORT_ERROR = None

try:
    from fast_alignment import FastAligner, AlignmentResourceLimit
except (ImportError, OSError) as exc:
    FastAligner = None
    FAST_ALIGNER_IMPORT_ERROR = exc
else:
    FAST_ALIGNER_IMPORT_ERROR = None


app = Flask(__name__)


@app.errorhandler(HTTPException)
def api_http_error(error):
    if request.path.startswith('/api/'):
        message = ('Inline form data exceeds the limit. Upload reads as a FASTQ/FASTA file instead.'
                   if error.code == 413 else error.description)
        return jsonify(error=message), error.code
    return error


def single_upload():
    files = request.files.getlist('fastq')
    if len(files) > 1:
        raise BadRequest('Send one fastq file per analysis request; multiple files are not combined.')
    return files[0] if files else None


@dataclass
class Read:
    name: str
    sequence: str
    mean_quality: float | None = None


@dataclass
class Alignment:
    ref_aligned: str
    read_aligned: str
    score: float
    identity: float
    coverage: float
    local_identity: float
    local_coverage: float
    strand: str
    ref_start: int
    read_name: str
    allele_sequence: str
    covers_cut_site: bool = False
    cut_site_distance: int = 0
    left_anchor_bases: int = 0
    right_anchor_bases: int = 0
    raw_identity: float = 0.0
    ambiguous_mapping: bool = False


BASE_COMPLEMENT = str.maketrans("ACGTNacgtn", "TGCANtgcan")
DEFAULT_INDEL_WINDOW = 30
DEFAULT_MIN_COVERAGE_PERCENT = 70
DEFAULT_MIN_IDENTITY_PERCENT = 70
DEFAULT_MIN_LOCAL_IDENTITY_PERCENT = 80
DEFAULT_MIN_READ_QUALITY = 7
DEFAULT_MIN_ALLELE_FREQUENCY = 5.0
DEFAULT_MAX_READS = 0  # zero means all reads
MIN_ANCHOR_BASES = 12
MAX_AMBIGUITY_CELLS = 32_000_000
MAX_ANALYSIS_SECONDS = 300


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/about")
def about():
    return redirect(url_for("index", _anchor="site-footer"))


@app.get("/license")
def license_notice():
    return send_from_directory(app.root_path, 'LICENSE', mimetype='text/plain')


@app.get("/third-party-licenses")
def third_party_licenses():
    return render_template("third_party_licenses.html")


@app.get("/third-party-licenses/inventory.txt")
def dependency_inventory():
    return send_from_directory(app.root_path, 'THIRD_PARTY_LICENSES.md', mimetype='text/plain')


@app.get("/third-party-licenses/<filename>")
def dependency_notice(filename):
    if filename not in {'Edlib-MIT.txt', 'Biopython.txt', 'Parasail.txt', 'Cloudflare-MIT.txt'}:
        abort(404)
    return send_from_directory(Path(app.root_path) / 'licenses', filename, mimetype='text/plain')


@app.get("/how-it-works")
def how_it_works():
    return render_template("how_it_works.html")


@app.get("/how-it-works/workflow.svg")
def workflow_figure():
    return send_from_directory(app.static_folder, "cloneardo_pipeline.svg")


@app.get("/api/issue-reports/config")
def local_issue_reporting_configuration():
    # The protected Cloudflare gateway owns reporting; the analysis container
    # has neither reporting credentials nor permission to send reports.
    return jsonify(enabled=False), 200, {"Cache-Control": "no-store"}


@app.post("/api/issue-reports")
def local_issue_reporting_unavailable():
    return jsonify(error="Issue reporting has not been enabled on this installation."), 503, {"Cache-Control": "no-store"}


@app.get("/api/issue-reports/config")
def local_issue_reporting_configuration():
    # The protected Cloudflare gateway owns reporting; the analysis container
    # has neither reporting credentials nor permission to send reports.
    return jsonify(enabled=False), 200, {"Cache-Control": "no-store"}


@app.post("/api/issue-reports")
def local_issue_reporting_unavailable():
    return jsonify(error="Issue reporting has not been enabled on this installation."), 503, {"Cache-Control": "no-store"}


@app.post("/api/analyze")
def analyze_upload():
    uploaded = single_upload()
    reads_text = io.TextIOWrapper(uploaded.stream, encoding="utf-8") if uploaded else request.form.get("reads", "")
    try:
        response = app.make_response(run_analysis(
            reference_text=request.form.get("reference", ""),
            guide_text=request.form.get("guide", ""),
            reads_text=reads_text,
            form=request.form,
        ))
        if uploaded and response.status_code == 200:
            durable_id = opaque_id(request.headers.get('X-Cloneardo-Job-Id'))
            if durable_id:
                response.headers['X-Cloneardo-Usage-Receipt'] = json.dumps(
                    make_receipt({**request.form, 'usage_sample': durable_id}))
            else:
                record_upload(request.form)
        return response
    finally:
        if uploaded:
            reads_text.close()


@app.post("/api/analyze-example")
def analyze_example():
    test_dir = Path(app.root_path) / "test_data"
    reference = (test_dir / "reference.fasta").read_text(encoding="utf-8")
    guide = (test_dir / "guide.txt").read_text(encoding="utf-8").strip()
    reads_text = (test_dir / "synthetic_reads.fastq").read_text(encoding="utf-8")

    return run_analysis(
        reference_text=reference,
        guide_text=guide,
        reads_text=reads_text,
        form={
            "min_read_quality": str(DEFAULT_MIN_READ_QUALITY),
            "min_allele_frequency": str(DEFAULT_MIN_ALLELE_FREQUENCY),
            "max_reads": str(DEFAULT_MAX_READS),
            "sample_name": "Synthetic test",
        },
    )


def run_analysis(reference_text: str, guide_text: str, reads_text, form: dict[str, str] | Any,
                 progress=None, timeout_seconds=None):
    started = time.monotonic()
    time_limit = MAX_ANALYSIS_SECONDS if timeout_seconds is None else timeout_seconds
    if PairwiseAligner is None:
        return jsonify({"error": f"Biopython is required for alignment: {ALIGNER_IMPORT_ERROR}"}), 500
    try:
        from anchored_engine import Anchored, AnalysisDeadlineExceeded
        from anchored_results import present
    except (ImportError, OSError) as exc:
        return jsonify({"error": f"Install the updated requirements for the anchored engine: {exc}"}), 500
    try:
        reference = clean_sequence(reference_text)
        guide = clean_sequence(guide_text, allow_rna=True)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if len(reference) < 40:
        return jsonify({"error": "Reference sequence must be at least 40 bases."}), 400
    try:
        reads = parse_reads(reads_text)
    except UnicodeDecodeError:
        return jsonify({"error": "Upload an uncompressed UTF-8 FASTQ or FASTA file."}), 400
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if not reads:
        return jsonify({"error": "No FASTQ/FASTA reads were found."}), 400

    try:
        cut_site, cut_site_source = infer_cut_site(reference, guide, form.get("cut_site"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    try:
        min_read_quality = numeric_parameter(form.get("min_read_quality"), DEFAULT_MIN_READ_QUALITY,
                                             "Min read quality", integer=True, maximum=93)
        min_allele_frequency = numeric_parameter(form.get("min_allele_frequency"), DEFAULT_MIN_ALLELE_FREQUENCY,
                                                "Allele frequency", maximum=100)
        max_reads = numeric_parameter(form.get("max_reads"), DEFAULT_MAX_READS,
                                      "Max reads", integer=True, maximum=2**53 - 1)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    sample_name = form.get("sample_name") or "Untitled sample"

    quality_filtered = [read for read in reads if read.mean_quality is None or read.mean_quality >= min_read_quality]
    # Sampling across the whole file avoids the original first-N bias.
    selected = quality_filtered
    if max_reads and len(selected) > max_reads:
        selected = random.Random(0).sample(selected, max_reads)
    stats = {
        "parsed": len(reads), "quality_passed": len(quality_filtered),
        "processed": 0, "aligned": 0,
        "not_analyzed_read_limit": len(quality_filtered) - len(selected),
        "rejected_quality": len(reads) - len(quality_filtered),
        "rejected_no_alignment": 0, "rejected_cut_site": 0,
        "rejected_anchors": 0, "rejected_coverage": 0, "rejected_identity": 0,
        "rejected_ambiguous": 0, "rejected_resource": 0, "rejected_examples": [],
    }
    if len(reference) > 20000:
        return jsonify({"error": "Use an amplicon reference of at most 20,000 bases."}), 400
    if not 0 <= min_allele_frequency <= 100 or not 0 <= min_read_quality <= 93:
        return jsonify({"error": "Allele frequency must be 0 to 100% and read quality 0 to 93."}), 400
    deadline = started + time_limit
    def report_progress(done, total):
        stats['processed'] = done
        if progress:
            progress(done, total)
    try:
        result = Anchored(reference, cut_site).batch(
            [(read.name, read.sequence, None) for read in selected],
            min_frequency=float(Decimal(str(min_allele_frequency)) / 100), progress=report_progress, deadline=deadline)
        stats.update(processed=len(selected), aligned=result["informative"],
                     rejected_anchors=result["rejected"].get("no_unique_anchor_pair", 0),
                     rejected_resource=result["rejected"].get("resource", 0),
                     uncertain_mapping=result["rejected"].get("uncertain_mapping", 0),
                     unassigned_ambiguous=result["unassigned"].get("ambiguous_assignment", 0),
                     unassigned_no_call=result["unassigned"].get("no_call_bases", 0),
                     unassigned_poor_fit=result["unassigned"].get("poor_fit", 0))
        presentation = present(reference, cut_site, result, min_allele_frequency)
        if time.monotonic() >= deadline:
            raise AnalysisDeadlineExceeded()
    except AnalysisDeadlineExceeded:
        stats['incomplete'] = True
        return jsonify({"error": "Analysis exceeded the time limit. Set Max reads to a smaller sample and retry.",
                        "filter_breakdown": stats, "incomplete": True}), 422
    warnings = list(presentation["analysis_confidence"]["reasons"])
    if any(key in form for key in ("indel_window", "min_coverage", "min_identity", "min_local_identity")):
        warnings.append("Legacy window and affine identity/coverage settings are not used. The anchored engine evaluates complete supported target sequences.")
    if stats["rejected_resource"]:
        warnings.append(f"{stats['rejected_resource']} reads exceeded the per-read resource budget and were excluded.")
    if result["parameters"]["candidates_omitted"]:
        warnings.append(f"{result['parameters']['candidates_omitted']} seed-supported candidate variants exceeded the discovery limit. Minor-allele discovery may be incomplete; excluded candidates were not individually evaluated.")
    if presentation["unassigned_reads"]:
        warnings.append(f"{presentation['unassigned_reads']} informative reads could not be assigned to a supported allele; they are not WT.")
    if presentation["unresolved_reads"]:
        warnings.append(f"{presentation['unresolved_reads']} reads support unresolved structure; no reading-frame call is made for them.")
    summary = {"parsed_reads": len(reads), "quality_filtered_reads": len(quality_filtered),
               "analyzed_reads": len(selected), "filter_breakdown": stats, "warnings": warnings}
    if not result["informative"]:
        return jsonify({"error": "No reads provided a reliable unique anchor on both sides of the target.",
                        **summary, "best_rejected_alignment": None}), 400
    return jsonify({
        "sample_name": sample_name, "timestamp": datetime.now(timezone.utc).isoformat(),
        "cut_site": cut_site + 1, "cut_site_source": cut_site_source,
        "reference_length": len(reference), **summary, "good_reads": result["informative"],
        **presentation, "min_allele_frequency": min_allele_frequency,
        "analysis_engine": "anchored_edlib_v2",
        "parameters": {"sample_name": sample_name, "guide": guide, "cut_site": cut_site + 1,
            "cut_site_source": cut_site_source, "alignment_scope": "two_sided_outward_anchors",
            "aligner": "edlib_supported_alleles", "anchor_bases": 20, "anchor_step_bases": 10,
            "anchor_substitutions_allowed": 1, "anchor_indels_allowed": 0,
            "anchor_reference_uniqueness": "both_strands_overlapping_within_two_substitutions",
            "anchor_boundary_validation": "disjoint_outer_anchor_or_terminal_context",
            "initial_anchor_offset": 20, "maximum_anchor_offset": 640,
            "assignment_error_fraction": .08, "minimum_assignment_error_budget": 3,
            "screening_allele_floor_percent": 5,
            "allele_discovery": result["parameters"],
            "substitution_policy": "shared indel evidence; substitutions are not genotyped",
            "percentage_denominator": "all informative two-anchor reads, including unassigned reads",
            "identity_metric": "edit distance to supported allele; anchors require complete gap-free matches",
            "min_read_quality": min_read_quality, "min_allele_frequency_percent": min_allele_frequency,
            "max_reads": max_reads, "sampling": "all" if not stats["not_analyzed_read_limit"] else "random_seed_0"},
        "elapsed_seconds": round(time.monotonic() - started, 2),
    })


def alignment_summary(alignment: Alignment | None):
    if alignment is None:
        return None
    return {"read": alignment.read_name, "strand": alignment.strand,
            "coverage": round(alignment.local_coverage, 3), "identity": round(alignment.identity, 3),
            "local_identity": round(alignment.local_identity, 3), "covers_cut_site": alignment.covers_cut_site,
            "cut_site_distance": alignment.cut_site_distance}


def parse_reads(source) -> list[Read]:
    """Read one record at a time; never retain the file's quality lines."""
    stream = io.StringIO(source) if isinstance(source, str) else source
    lines = iter(enumerate((line.rstrip("\r\n") for line in stream), 1))
    # Normalize only the file prefix/header indentation. Quality lines must
    # retain every character and must never be treated as raw sequence.
    first = next(((number, line.lstrip("\ufeff \t\v\f")) for number, line in lines
                  if line.strip("\ufeff \t\v\f")), None)
    if first is None:
        return []
    if first[1].startswith("@"):
        reads = []
        pending = first
        while pending is not None:
            line_number, header = pending
            header = header.strip()
            if not header.startswith("@"):
                # Permit trailing blank lines, but not blank lines between records.
                if not header and all(not line.strip() for _, line in lines):
                    break
                raise ValueError(f"Invalid FASTQ header at line {line_number}.")
            parts = []
            separator = False
            for _, line in lines:
                if line.startswith("+"):
                    if line[1:] and line[1:] != header[1:]:
                        raise ValueError(f"FASTQ '+' title does not match the header for {header}.")
                    separator = True
                    break
                parts.append(line.strip())
            sequence = "".join(parts).upper()
            if not sequence or re.search(r"[^ACGTN]", sequence) or not separator:
                raise ValueError(f"Invalid FASTQ sequence or missing '+' separator for {header}.")
            quality_length = 0
            quality_sum = 0
            while quality_length < len(sequence):
                quality = next(lines, None)
                if quality is None:
                    break
                _, quality_line = quality
                if re.search(r"[^\x21-\x7e]", quality_line):
                    raise ValueError(f"Invalid FASTQ quality characters for {header}.")
                quality_length += len(quality_line)
                quality_sum += sum(quality_line.encode("ascii")) - 33 * len(quality_line)
            if quality_length != len(sequence):
                raise ValueError(f"FASTQ sequence/quality lengths differ for {header}.")
            reads.append(Read(header[1:] or f"read_{len(reads) + 1}", sequence,
                              quality_sum / quality_length))
            pending = next(lines, None)
        return reads

    if first[1].startswith(">"):
        reads = []
        current_name = ""
        current_sequence: list[str] = []
        def append_fasta_record():
            sequence = clean_sequence(''.join(current_sequence))
            if not sequence:
                raise ValueError(f"Empty FASTA record: {current_name or '(unnamed)' }.")
            reads.append(Read(current_name, sequence))
        for _, line in chain([first], lines):
            line = line.lstrip()
            if line.startswith(">"):
                if current_name:
                    append_fasta_record()
                current_name = line[1:].strip()
                if not current_name:
                    raise ValueError('FASTA records must have a nonempty header.')
                current_sequence = []
            else:
                current_sequence.append(line)
        append_fasta_record()
        return reads

    reads, parts = [], []
    for _, line in chain([first], lines, [(0, "")]):
        if line.strip():
            parts.append(line)
        elif parts:
            sequence = clean_sequence("\n".join(parts))
            if sequence:
                reads.append(Read(f"read_{len(reads) + 1}", sequence))
            parts = []
    return reads


def clean_sequence(value: str, *, allow_rna=False) -> str:
    """Remove formatting only. Never delete or guess a biological base."""
    lines = [line.strip() for line in value.lstrip("\ufeff \t\r\n\v\f").splitlines()]
    if sum(line.startswith(">") for line in lines) > 1:
        raise ValueError("Enter one reference/guide sequence, not multiple FASTA records.")
    sequence = re.sub(r"\s+", "", "".join(line for line in lines if not line.startswith(">"))).upper()
    if allow_rna:
        sequence = sequence.replace("U", "T")
    invalid = re.search(r"[^ACGTN]", sequence)
    if invalid:
        raise ValueError(f"Unsupported sequence symbol '{invalid.group()}' at base {invalid.start() + 1}. "
                         "Use A, C, G, T or N; ambiguity codes are not supported. RNA U is accepted in guides only.")
    return sequence


def reverse_complement(sequence: str) -> str:
    return sequence.translate(BASE_COMPLEMENT)[::-1].upper()


def mean_phred_quality(quality: str) -> float | None:
    if not quality:
        return None
    return (sum(quality.encode("ascii")) - 33 * len(quality)) / len(quality)


def infer_cut_site(reference: str, guide: str, explicit_cut: str | None) -> tuple[int, str]:
    if explicit_cut is not None and str(explicit_cut).strip():
        coordinate = numeric_parameter(explicit_cut, None, "Cut site", integer=True,
                                       minimum=1, maximum=len(reference))
        return coordinate - 1, "explicit"
    guide = clean_sequence(guide, allow_rna=True)
    if not guide:
        raise ValueError("Enter a 20-base SpCas9 guide sequence without the PAM.")
    if len(guide) != 20 or "N" in guide:
        raise ValueError("Automatic targeting requires a 20-base A/C/G/T/U SpCas9 guide without the PAM.")
    matches = []
    for query, offset, source in ((guide, 17, "guide_sense"),
                                  (reverse_complement(guide), 3, "guide_antisense")):
        position = reference.find(query)
        while position >= 0:
            matches.append((position + offset, source))
            position = reference.find(query, position + 1)
    if not matches:
        raise ValueError("Guide was not found in the reference on either strand. Check the guide sequence and reference amplicon.")
    if len(matches) != 1:
        raise ValueError("Guide matches multiple positions or orientations, so the cut position cannot be determined uniquely. "
                         "Check that the reference is the intended amplicon containing a single guide match.")
    return matches[0]


def best_orientation_alignment(reference: str, read: Read, genomic_window_start: int,
                               cut_site: int, indel_window: int = DEFAULT_INDEL_WINDOW,
                               aligner=None) -> Alignment:
    engine = aligner if aligner is not None else FastAligner(reference)
    reverse = reverse_complement(read.sequence)
    path = engine.align(read.sequence, reverse)
    if path is None:
        return empty_alignment("sense", read.name)
    def native_alignment():
        result = build_alignment(path.reference, path.read, genomic_window_start + path.ref_start,
                                 len(reference), path.strand, read.name, cut_site, indel_window, path.score)
        result.ambiguous_mapping = path.ambiguous
        return result
    if path.ambiguous:
        return native_alignment()
    ref_bases = len(path.reference) - path.reference.count("-")
    covers_cut = genomic_window_start + path.ref_start <= cut_site < genomic_window_start + path.ref_start + ref_bases
    if not covers_cut and not path.repetitive:
        return native_alignment()
    query = reverse if path.strand == "antisense" else read.sequence
    runs = list(indel_runs(path.reference, path.read, genomic_window_start + path.ref_start))
    # Preserve established representations for complex edits and gaps that can
    # slide through a repeat without changing their score.
    internal_tie = len(runs) > 1
    for start, end, event in runs:
        ungapped = path.read if event["type"] == "insertion" else path.reference
        internal_tie |= (start > 0 and ungapped[start - 1] == ungapped[end - 1])
        internal_tie |= (end < len(ungapped) and ungapped[end] == ungapped[start])
    recovered = engine.recover_paths(query, path)
    if recovered:
        if not internal_tie and not path.repetitive and len(recovered) == 1:
            return native_alignment()
        first = recovered[0]
        best = build_alignment(first.reference, first.read, genomic_window_start + first.ref_start,
                               len(reference), first.strand, read.name, cut_site, indel_window, first.score)
        if len(recovered) > 1:
            second = recovered[1]
            first_span = (first.ref_start, first.ref_start + len(first.reference.replace("-", "")))
            second_span = (second.ref_start, second.ref_start + len(second.reference.replace("-", "")))
            if first_span != second_span:
                first_events = [event for _, _, event in indel_runs(first.reference, first.read,
                    genomic_window_start + first.ref_start) if event_overlaps(event, cut_site, indel_window)]
                second_events = [event for _, _, event in indel_runs(second.reference, second.read,
                    genomic_window_start + second.ref_start) if event_overlaps(event, cut_site, indel_window)]
                cut = cut_site - genomic_window_start
                best.ambiguous_mapping = (path_cut_coordinate(first, cut) is None
                    or path_cut_coordinate(first, cut) != path_cut_coordinate(second, cut)
                    or event_key(first_events) != event_key(second_events))
        return best
    tied_boundaries = path.endpoints_tied or engine.has_tied_boundaries(query)
    if internal_tie or tied_boundaries or path.repetitive:
        check_reference, check_query, offset = reference, query, genomic_window_start
        if not tied_boundaries:
            # All optimal paths have these same endpoints. Refining just this
            # rectangle preserves their scores/order without aligning flanks
            # that cannot belong to any optimal path.
            ref_bases = len(path.reference) - path.reference.count("-")
            read_bases = len(path.read) - path.read.count("-")
            check_reference = reference[path.ref_start:path.ref_start + ref_bases]
            check_query = query[path.read_start:path.read_start + read_bases]
            offset += path.ref_start
        if len(check_reference) * len(check_query) > MAX_AMBIGUITY_CELLS:
            raise AlignmentResourceLimit("Candidate exceeds the alternative-path check memory budget.")
        return affine_alignment(check_reference, check_query, path.strand, read.name,
                                offset, cut_site, indel_window, reference_length=len(reference),
                                fixed_endpoints=not tied_boundaries)
    return native_alignment()


def path_cut_coordinate(path, cut_site):
    ri, qi = path.ref_start, path.read_start
    for r, q in zip(path.reference, path.read):
        if r != "-" and ri == cut_site:
            return qi
        ri += r != "-"
        qi += q != "-"
    return None


def affine_alignment(reference: str, query: str, strand: str, read_name: str,
                     genomic_window_start: int, cut_site: int, indel_window: int,
                     reference_length: int | None = None, fixed_endpoints: bool = False) -> Alignment:
    if not query:
        return empty_alignment(strand, read_name)
    # Only use global refinement after the full local search has proved all
    # optimal paths share the cropped endpoints. The optimal path set is then
    # identical, and the recurrence no longer needs to search for local ends.
    aligner = PairwiseAligner(mode="global" if fixed_endpoints else "local", match_score=2, mismatch_score=-3,
                             open_gap_score=-6, extend_gap_score=-0.1)
    aligner.wildcard = "N"
    candidates = iter(aligner.align(reference, query))
    first = next(candidates, None)
    if first is None:
        return empty_alignment(strand, read_name)
    # Do not call len() or enumerate optimal paths: repeats can produce billions.
    second = next(candidates, None)
    ref_text, read_text = first[0], first[1]
    ref_start = genomic_window_start + int(first.coordinates[0, 0])
    result = build_alignment(ref_text, read_text, ref_start,
                             len(reference) if reference_length is None else reference_length, strand,
                             read_name, cut_site, indel_window, first.score)
    # Two optimal paths can describe gap placements at one locus while hiding
    # further equally scoring loci. Check all endpoint cells, not two paths.
    if not fixed_endpoints:
        result.ambiguous_mapping = FastAligner(reference).has_tied_boundaries(query)
    if second is not None:
        first_span = (int(first.coordinates[0, 0]), int(first.coordinates[0, -1]))
        second_span = (int(second.coordinates[0, 0]), int(second.coordinates[0, -1]))
        if first_span != second_span:
            # Equal-score clipping at a noisy read end does not make the edit
            # ambiguous when the cut maps to the same read base and call.
            alternate_events = [event for _, _, event in indel_runs(
                second[0], second[1], genomic_window_start + second_span[0])
                if event_overlaps(event, cut_site, indel_window)]
            first_events = [event for _, _, event in indel_runs(ref_text, read_text, ref_start)
                            if event_overlaps(event, cut_site, indel_window)]
            first_cut = cut_read_coordinate(first, cut_site - genomic_window_start)
            result.ambiguous_mapping |= (
                first_cut is None or first_cut != cut_read_coordinate(second, cut_site - genomic_window_start)
                or event_key(first_events) != event_key(alternate_events)
            )
    return result


def cut_read_coordinate(alignment, cut_site: int):
    for index in range(alignment.coordinates.shape[1] - 1):
        ref_start, ref_end = alignment.coordinates[0, index:index + 2]
        read_start, read_end = alignment.coordinates[1, index:index + 2]
        if ref_start <= cut_site < ref_end:
            return int(read_start if read_start == read_end else read_start + cut_site - ref_start)
    return None


def event_overlaps(event: dict[str, Any], cut_site: int, window: int) -> bool:
    start = event["position"] - 1
    end = start + (event["size"] - 1 if event["type"] == "deletion" else 1)
    return start <= cut_site + window and end >= cut_site - window


def indel_runs(ref_text: str, read_text: str, ref_start: int):
    """Yield complete gap runs with 1-based positions, including runs outside the cut window."""
    ref_pos = ref_start - 1
    index = 0
    while index < len(ref_text):
        r, q = ref_text[index], read_text[index]
        if r != "-":
            ref_pos += 1
        if r == "-" or q == "-":
            kind = "insertion" if r == "-" else "deletion"
            start = index
            sequence = []
            while index < len(ref_text) and (ref_text[index] == "-" if kind == "insertion" else read_text[index] == "-"):
                sequence.append(read_text[index] if kind == "insertion" else ref_text[index])
                index += 1
            event = {"type": kind, "position": ref_pos + 1, "size": len(sequence), "sequence": "".join(sequence)}
            yield start, index, event
            if kind == "deletion":
                ref_pos += len(sequence) - 1
        else:
            index += 1


def build_alignment(ref_text: str, read_text: str, ref_start: int, reference_length: int,
                    strand: str, read_name: str, cut_site: int, indel_window: int, score: float) -> Alignment:
    runs = list(indel_runs(ref_text, read_text, ref_start))
    target_runs = [(start, end, event) for start, end, event in runs if event_overlaps(event, cut_site, indel_window)]
    exempt = set()
    # Flank evidence is outside the entire edit, even when the deleted cut window is empty.
    left_boundary = cut_site
    right_boundary = cut_site
    for start, end, event in target_runs:
        exempt.update(range(start, end))
        pos = event["position"] - 1
        boundary = pos + (1 if event["type"] == "insertion" else 0)
        left_boundary = min(left_boundary, boundary)
        right_boundary = max(right_boundary, pos + (event["size"] if event["type"] == "deletion" else 1))
    columns = []
    ref_pos = ref_start - 1
    matches = 0
    for index, (r, q) in enumerate(zip(ref_text, read_text)):
        if r != "-":
            ref_pos += 1
        paired = r in "ACGT" and q in "ACGT"
        match = paired and r == q
        matches += match
        if index not in exempt:
            columns.append((ref_pos, r, q, paired, match))
    left_expected = min(30, max(0, left_boundary))
    right_expected = min(30, max(0, reference_length - right_boundary))
    left = [col for col in columns if left_boundary - left_expected <= col[0] < left_boundary]
    right = [col for col in columns if right_boundary <= col[0] < right_boundary + right_expected]
    left_bases = sum(col[3] for col in left)
    right_bases = sum(col[3] for col in right)
    local_identity = min(sum(col[4] for col in left) / max(1, len(left)),
                         sum(col[4] for col in right) / max(1, len(right)))
    local_coverage = min(left_bases / max(1, left_expected), right_bases / max(1, right_expected))
    covered_ref = sum(r != "-" for r in ref_text)
    distance = cut_site_distance_from_span(ref_start, covered_ref, cut_site)
    return Alignment(ref_aligned=ref_text, read_aligned=read_text, score=score,
        identity=matches / max(1, len(ref_text) - len(exempt)),
        raw_identity=matches / max(1, len(ref_text)), coverage=covered_ref / max(1, reference_length),
        local_identity=local_identity, local_coverage=min(1.0, local_coverage), strand=strand,
        ref_start=ref_start, read_name=read_name, allele_sequence=read_text.replace("-", ""),
        covers_cut_site=distance == 0, cut_site_distance=distance,
        left_anchor_bases=left_bases, right_anchor_bases=right_bases)


def alignment_rank(alignment: Alignment) -> tuple:
    return (alignment.score, alignment.local_identity, alignment.identity)


def empty_alignment(strand: str, read_name: str) -> Alignment:
    return Alignment(
        ref_aligned="",
        read_aligned="",
        score=-10**9,
        identity=0,
        coverage=0,
        local_identity=0,
        local_coverage=0,
        strand=strand,
        ref_start=0,
        read_name=read_name,
        allele_sequence="",
        covers_cut_site=False,
        cut_site_distance=10**9,
    )


def cut_site_distance_from_span(ref_start: int, covered_ref: int, cut_site: int) -> int:
    if covered_ref <= 0:
        return 10**9
    ref_end = ref_start + covered_ref - 1
    if cut_site < ref_start:
        return ref_start - cut_site
    if cut_site > ref_end:
        return cut_site - ref_end
    return 0



def call_indels(alignment: Alignment, cut_site: int, indel_window: int) -> dict[str, Any]:
    events = [event for _, _, event in indel_runs(alignment.ref_aligned, alignment.read_aligned, alignment.ref_start)
              if event_overlaps(event, cut_site, indel_window)]

    net_length = sum(event["size"] if event["type"] == "insertion" else -event["size"] for event in events)
    indel_size = sum(event["size"] for event in events)
    label = describe_events(events, net_length)
    effect = "wt" if not events else "in-frame" if abs(net_length) % 3 == 0 else "frameshift"
    indel_type = classify_indel_type(events)

    return {
        "read": alignment.read_name,
        "strand": alignment.strand,
        "identity": round(alignment.identity, 3),
        "raw_identity": round(alignment.raw_identity, 3),
        "local_identity": round(alignment.local_identity, 3),
        "left_anchor_bases": alignment.left_anchor_bases,
        "right_anchor_bases": alignment.right_anchor_bases,
        "coverage": round(alignment.coverage, 3),
        "events": events,
        "event_key": event_key(events),
        "label": label,
        "net_length": net_length,
        "indel_size": indel_size,
        "indel_type": indel_type,
        "effect": effect,
        "is_frameshift": effect == "frameshift",
        "allele_sequence": alignment.allele_sequence,
        "alignment_view": alignment_view(alignment, cut_site),
        "ref_alignment": trim_alignment(alignment.ref_aligned),
        "read_alignment": trim_alignment(alignment.read_aligned),
    }


def describe_events(events: list[dict[str, Any]], net_length: int) -> str:
    if not events:
        return "WT-like"
    if len(events) == 1:
        event = events[0]
        sign = "+" if event["type"] == "insertion" else "-"
        return f"{sign}{event['size']}@{event['position']}"

    position = min(event["position"] for event in events)
    sign = "+" if net_length > 0 else ""
    return f"complex {sign}{net_length}@{position}"


def event_key(events: list[dict[str, Any]]) -> tuple[tuple[str, int, int, str], ...]:
    return tuple((event["type"], event["position"], event["size"], event["sequence"]) for event in events)


def classify_indel_type(events: list[dict[str, Any]]) -> str:
    if not events:
        return "none"
    types = {event["type"] for event in events}
    if len(types) == 1:
        return types.pop()
    return "complex"


def alignment_view(alignment: Alignment, cut_site: int, width: int = 96) -> dict[str, Any]:
    cut_index = aligned_cut_index(alignment, cut_site)
    start = max(0, cut_index - width // 2)
    end = min(len(alignment.ref_aligned), start + width)
    start = max(0, end - width)

    return {
        "reference": alignment.ref_aligned[start:end],
        "allele": alignment.read_aligned[start:end],
        "cut_index": cut_index - start,
    }


def aligned_cut_index(alignment: Alignment, cut_site: int) -> int:
    ref_pos = alignment.ref_start - 1
    for index, ref_base in enumerate(alignment.ref_aligned):
        if ref_base != "-":
            ref_pos += 1
        if ref_pos >= cut_site:
            return index
    return max(0, len(alignment.ref_aligned) - 1)


class AlleleSummary:
    """Accumulate counts and one representative per allele, not per read."""

    def __init__(self):
        self.grouped = {}
        self.total = 0
        self.outcomes = Counter()

    def add(self, call):
        self.total += 1
        self.outcomes[call["effect"]] += 1
        key = call["event_key"]
        group = self.grouped.setdefault(
            key,
            {
                "label": call["label"],
                "events": call["events"],
                "allele_sequence": call["allele_sequence"],
                "alignment_view": call["alignment_view"],
                "net_length": call["net_length"],
                "indel_size": call["indel_size"],
                "indel_type": call["indel_type"],
                "effect": call["effect"],
                "frameshift_status": call["is_frameshift"],
                "reads": 0,
                "read_count": 0,
                "percentage": 0.0,
                "allele_percentage": 0.0,
                "sense_reads": 0,
                "antisense_reads": 0,
                "example_reads": [],
            },
        )
        group["reads"] += 1
        group["read_count"] += 1
        group[f"{call['strand']}_reads"] += 1
        if len(group["example_reads"]) < 3:
            group["example_reads"].append(call["read"])

    def finish(self, min_allele_frequency):
        groups = list(self.grouped.values())
        for group in groups:
            percentage = round((group["reads"] / self.total) * 100, 1)
            group["percentage"] = percentage
            group["allele_percentage"] = percentage
            group["is_frameshift"] = group["effect"] == "frameshift"
            group["flag"] = "KO frameshift" if group["effect"] == "frameshift" else "Flag: in-frame/WT"

        filtered = [group for group in groups if group["percentage"] >= min_allele_frequency]
        return sorted(filtered, key=lambda item: item["reads"], reverse=True)

    def screening_alleles(self):
        """Keep major-allele evidence independent of the display threshold.

        At the current 20% major-allele floor at most five groups can qualify.
        These are observed allele groups, not phased biological chromosomes.
        """
        return [
            {key: group[key] for key in ("effect", "net_length", "indel_type", "read_count", "events")}
            for group in sorted(self.grouped.values(), key=lambda item: item["reads"], reverse=True)[:5]
        ]


def group_indels(calls: list[dict[str, Any]], min_allele_frequency: float) -> list[dict[str, Any]]:
    summary = AlleleSummary()
    for call in calls:
        summary.add(call)
    return summary.finish(min_allele_frequency)


def trim_alignment(sequence: str, max_length: int = 160) -> str:
    if len(sequence) <= max_length:
        return sequence
    half = max_length // 2
    return f"{sequence[:half]}...{sequence[-half:]}"


def numeric_parameter(value, default, label, *, integer=False, minimum=0, maximum=100):
    """Default only omitted fields; reject invalid or out-of-range numbers."""
    text = "" if value is None else str(value).strip()
    if not text:
        return default
    try:
        if len(text) > 100 or not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", text):
            raise InvalidOperation
        number = Decimal(text)
        if not number.is_finite() or not minimum <= number <= maximum:
            raise InvalidOperation
        if integer and number != number.to_integral_value():
            raise InvalidOperation
    except InvalidOperation:
        kind = "whole number" if integer else "number"
        raise ValueError(f"{label} must be a {kind} between {minimum} and {maximum}.") from None
    return int(number) if integer else float(number)


from analysis_jobs import register_analysis_jobs

register_analysis_jobs(app, run_analysis)
start_receipt_replay()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "").lower() in {"1", "true", "yes"}
    app.run(host="0.0.0.0", port=port, debug=debug, use_reloader=False)
