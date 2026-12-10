"""Create a truth-selected, exact-match FASTQ subset for synthetic controls.

Unlike the app's indel caller, selection uses literal substring matching to
independently supplied design sequences. Original FASTQ record bytes are copied
without trimming, correction, quality changes, orientation changes or duplication.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from Bio import SeqIO


FILE_DESIGNS = {
    "D1.rawdata.fastq": "EMX1_amp_del1", "D3.rawdata.fastq": "EMX1_amp_del3",
    "D10.rawdata.fastq": "EMX1_amp_del10", "D30.rawdata.fastq": "EMX1_amp_del30",
    "D100.rawdata.fastq": "EMX1_amp_del100", "in1.rawdata.fastq": "EMX1_amp_ins1",
    "in5.rawdata.fastq": "EMX1_amp_ins5", "WT.rawdata.fastq": "EMX1_amp_WT",
    "JUNK.rawdata.fastq": "negative_control",
}
COMPLEMENT = str.maketrans("ACGT", "TGCA")


@dataclass(frozen=True)
class Design:
    name: str
    sequence: str
    start: int = 0
    end: int = 0


def reverse_complement(sequence):
    return sequence.translate(COMPLEMENT)[::-1]


def feature_cut(feature):
    if len(feature.location) != 20 or feature.location.strand not in (1, -1):
        raise ValueError('Expected an oriented 20-base SpCas9 sgRNA feature without its PAM.')
    return int(feature.location.start) + (17 if feature.location.strand == 1 else 3)


def edit_interval(reference, sequence):
    """Return one minimal replacement interval using exact common flanks."""
    prefix = 0
    while prefix < min(len(reference), len(sequence)) and reference[prefix] == sequence[prefix]:
        prefix += 1
    suffix = 0
    while (suffix < min(len(reference) - prefix, len(sequence) - prefix)
           and reference[-suffix - 1] == sequence[-suffix - 1]):
        suffix += 1
    return prefix, len(sequence) - suffix


def read_fastq(path):
    """Yield validated records and their original bytes, including wrapped lines."""
    with path.open("rb") as handle:
        while header := handle.readline():
            if not header.startswith(b"@"):
                raise ValueError(f"{path.name}: expected FASTQ @ header")
            lines, pieces = [header], []
            while line := handle.readline():
                lines.append(line)
                if line.startswith(b"+"):
                    break
                pieces.append(line.rstrip(b"\r\n"))
            else:
                raise ValueError(f"{path.name}: missing + separator")
            sequence = b"".join(pieces)
            if not sequence:
                raise ValueError(f"{path.name}: empty read")
            quality_length = 0
            while quality_length < len(sequence):
                line = handle.readline()
                if not line:
                    raise ValueError(f"{path.name}: truncated quality")
                lines.append(line)
                quality = line.rstrip(b"\r\n")
                if any(q < 33 or q > 126 for q in quality):
                    raise ValueError(f"{path.name}: invalid quality character")
                quality_length += len(quality)
            if quality_length != len(sequence):
                raise ValueError(f"{path.name}: sequence/quality lengths differ")
            yield (header[1:].rstrip(b"\r\n").decode("ascii"), sequence.decode("ascii").upper(), b"".join(lines))


def exact_matches(sequence, template):
    for strand, oriented in (("sense", sequence), ("antisense", reverse_complement(sequence))):
        start = template.find(oriented)
        while start >= 0:
            yield strand, start, start + len(sequence)
            start = template.find(oriented, start + 1)


def select_read(sequence, expected, emx1_designs, negative_designs, anchor):
    if set(sequence) - set("ACGT"):
        return "non_ACGT_bases", None
    if len(sequence) < 2 * anchor:
        return "too_short_for_two_flanks", None
    if expected == "negative_control":
        for design in negative_designs:
            match = next(exact_matches(sequence, design.sequence), None)
            if match is not None:
                if any(next(exact_matches(sequence, d.sequence), None) is not None for d in emx1_designs.values()):
                    return "ambiguous_with_EMX1_design", None
                return "keep", (design.name, *match)
        return "no_exact_negative_design_match", None
    design = emx1_designs[expected]
    matches = list(exact_matches(sequence, design.sequence))
    if not matches:
        return "no_exact_expected_design_match", None
    informative = next((m for m in matches if m[1] <= design.start - anchor and m[2] >= design.end + anchor), None)
    if informative is None:
        return "does_not_span_edit_with_two_flanks", None
    if any(next(exact_matches(sequence, d.sequence), None) is not None
           for name, d in emx1_designs.items() if name != expected):
        return "also_matches_another_EMX1_design", None
    return "keep", (expected, *informative)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--designs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--anchor-bases", type=int, default=12)
    args = parser.parse_args()
    if args.anchor_bases < 1:
        parser.error("--anchor-bases must be positive")
    files = sorted(p for p in args.inputs.iterdir() if p.is_file() and p.suffix.lower() in (".fastq", ".fq"))
    unknown = [p.name for p in files if p.name not in FILE_DESIGNS]
    if unknown:
        parser.error(f"No expected design is specified for {unknown}")
    if not files:
        parser.error("No input FASTQs found")
    records = {p.stem: SeqIO.read(p, "snapgene") for p in args.designs.glob("*.dna")}
    reference = str(records["EMX1_amp_WT"].seq).upper()
    guide_feature = next(f for f in records["EMX1_amp_WT"].features if f.qualifiers.get("label") == ["sgRNA"])
    cut = feature_cut(guide_feature)
    emx1_designs = {}
    for name, record in records.items():
        if name.startswith("EMX1_amp_"):
            sequence = str(record.seq).upper()
            start, end = (cut, cut + 1) if sequence == reference else edit_interval(reference, sequence)
            emx1_designs[name] = Design(name, sequence, start, end)
    negatives = [Design(name, str(records[name].seq).upper()) for name in ("GFP_junk_sequence", "TERT_junk_sequence")]
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = {"method": "exact full-read substring match, either orientation; copy original record bytes",
        "anchor_bases_per_side": args.anchor_bases, "WT_cut_site_1based": cut + 1,
        "positive_controls": "must span expected edit plus both flanks and not exactly match another EMX1 design",
        "negative_control": "JUNK must exactly match GFP or TERT design and not any EMX1 amplicon; minimum length is twice anchor size",
        "warning": "Truth-selected idealized benchmark subset; not suitable for estimating accuracy or artifact rates on unfiltered sequencing data.",
        "designs": [{"file": p.name, "sha256": sha256(p)} for p in sorted(args.designs.glob("*.dna"))], "files": []}
    with (args.output / "filtering_decisions.tsv").open("w", encoding="utf-8", newline="") as decision_file:
        writer = csv.writer(decision_file, delimiter="\t")
        writer.writerow(("input_file", "read_header", "decision", "reason", "length", "design", "strand", "start_0based", "end_exclusive"))
        for path in files:
            counts, strands = Counter(), Counter()
            output = args.output / (path.name.removesuffix(".rawdata.fastq") + ".filtered.fastq")
            input_digest = sha256(path)
            with output.open("xb") as handle:
                for header, sequence, raw in read_fastq(path):
                    reason, match = select_read(sequence, FILE_DESIGNS[path.name], emx1_designs, negatives, args.anchor_bases)
                    counts[reason] += 1
                    writer.writerow((path.name, header, "keep" if match else "reject", reason, len(sequence), *(match or ("", "", "", ""))))
                    if match:
                        handle.write(raw)
                        strands[match[1]] += 1
            assert sha256(path) == input_digest, f"Input changed during filtering: {path}"
            item = {"input_file": path.name, "output_file": output.name, "expected_design": FILE_DESIGNS[path.name],
                    "input_sha256": input_digest, "output_sha256": sha256(output), "total": sum(counts.values()),
                    "retained": counts["keep"], "rejected": sum(counts.values()) - counts["keep"],
                    "reasons": dict(counts), "retained_strands": dict(strands)}
            manifest["files"].append(item)
            print(f"{path.name}: kept {item['retained']:,} / {item['total']:,}", flush=True)
    (args.output / "filtering_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    lines = ["# Expected-read FASTQ subset", "", manifest["method"], "",
             f"- Positive controls must span the expected edit with at least {args.anchor_bases} exact bases on each side (WT spans the annotated cut).",
             "- Each retained sequence must be unique to its assigned EMX1 design among the supplied amplicon designs.",
             "- Entire original read sequences, headers, quality strings and record bytes are retained without modification.",
             "- Reads with extra substitutions/indels, unmatched adapters, ambiguous bases, no edit-spanning evidence or ambiguous design matches are excluded.",
             "- JUNK retains exact GFP/TERT fragments as an off-target negative control; no EMX1 edit-spanning requirement applies to JUNK.",
             "", "This is a truth-selected, idealized subset. Use the original FASTQs to measure performance on actual sequencing noise; do not use this subset to claim real-world sensitivity or specificity.",
             "", "| Input | Retained | Total | Retained % |", "|---|---:|---:|---:|"]
    for item in manifest["files"]:
        lines.append(f"| {item['input_file']} | {item['retained']:,} | {item['total']:,} | {100*item['retained']/item['total']:.2f}% |")
    (args.output / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
