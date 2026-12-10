"""Filter unexpected target-region indels while preserving other read noise.

This is an explicitly caller-selected benchmark: the app's original radius-30
alignment/acceptance rules identify assessable target reads. Selection is checked
against separate synthetic designs. Nonassessable reads are preserved, not
assumed to have the expected allele. Records are copied verbatim.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys

from Bio import SeqIO

from filter_synthetic_controls import FILE_DESIGNS, read_fastq, sha256

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


def event_haplotype(reference, events):
    deleted = set()
    inserted = {}
    for event in events:
        if event['type'] == 'deletion':
            start = event['position'] - 1
            deleted.update(range(start, start + event['size']))
        else:
            inserted[event['position']] = inserted.get(event['position'], '') + event['sequence']
    pieces = []
    for i in range(len(reference) + 1):
        pieces.append(inserted.get(i, ''))
        if i < len(reference) and i not in deleted:
            pieces.append(reference[i])
    return ''.join(pieces)


def expected_target_indels(reference, events, expected_sequence, expected_event_count):
    # Do not demand exact sequence in the read: its substitutions and all events
    # outside the calling window remain untouched. Reconstruct only the indels.
    return len(events) == expected_event_count and event_haplotype(reference, events) == expected_sequence


def rejection_reason(alignment, mean_quality):
    if mean_quality is not None and mean_quality < app.DEFAULT_MIN_READ_QUALITY:
        return 'quality'
    if not alignment.ref_aligned:
        return 'no_alignment'
    if alignment.ambiguous_mapping:
        return 'ambiguous'
    if not alignment.covers_cut_site:
        return 'cut_site'
    if min(alignment.left_anchor_bases, alignment.right_anchor_bases) < app.MIN_ANCHOR_BASES:
        return 'anchors'
    if alignment.local_coverage < app.DEFAULT_MIN_COVERAGE_PERCENT / 100:
        return 'coverage'
    if (alignment.identity < app.DEFAULT_MIN_IDENTITY_PERCENT / 100
            or alignment.local_identity < app.DEFAULT_MIN_LOCAL_IDENTITY_PERCENT / 100):
        return 'identity'
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', required=True, type=Path)
    parser.add_argument('--designs', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    paths = sorted(p for p in args.inputs.iterdir() if p.is_file() and p.suffix.lower() in ('.fastq', '.fq'))
    if not paths or any(p.name not in FILE_DESIGNS for p in paths):
        parser.error('Input files must have known synthetic-control filenames')
    wt = SeqIO.read(args.designs/'EMX1_amp_WT.dna', 'snapgene')
    reference = app.clean_sequence(str(wt.seq))
    guide = app.clean_sequence(str(next(f for f in wt.features if f.qualifiers.get('label') == ['sgRNA']).extract(wt.seq)))
    cut, source = app.infer_cut_site(reference, guide, None)
    engine = app.FastAligner(reference)
    expected = {}
    for name in set(FILE_DESIGNS.values()) - {'negative_control'}:
        sequence = app.clean_sequence(str(SeqIO.read(args.designs/(name+'.dna'), 'snapgene').seq))
        alignment = app.best_orientation_alignment(reference, app.Read(name, sequence, 40), 0, cut, 30, engine)
        call = app.call_indels(alignment, cut, 30)
        assert event_haplotype(reference, call['events']) == sequence, name
        expected[name] = (sequence, len(call['events']), call['effect'], call['net_length'])
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = {
        'method': 'Remove only assessable reads with unexpected target-region indels; preserve all other raw record bytes',
        'calling_window_radius': 30, 'cut_site_1based': cut + 1, 'cut_site_source': source,
        'preserved_noise': 'Substitutions anywhere, all indels outside the calling window, adapters/tails, qualities, and nonassessable/nonspanning reads',
        'target_selection': 'Indels overlapping ±30 must have the expected event count and reconstruct the expected designed haplotype; equivalent repeated-base gap positions are allowed',
        'JUNK_selection': 'Preserve all original JUNK reads except those accepted as cut-spanning EMX1 reads by the same app filters',
        'selection_bias': 'Selected using this app and known designs. Use for workflow/controlled benchmarks, not independent accuracy or real-world error-rate estimation.',
        'files': [],
    }
    with (args.output/'filtering_decisions.tsv').open('w', encoding='utf-8', newline='') as handle:
        writer = csv.writer(handle, delimiter='\t')
        writer.writerow(('file', 'read_header', 'decision', 'reason', 'app_assessable', 'target_net_length', 'target_events'))
        for path in paths:
            input_hash = sha256(path)
            with path.open() as reads_handle:
                reads = app.parse_reads(reads_handle)
            counts, accepted_outcomes, removed_outcomes = Counter(), Counter(), Counter()
            kept_assessable = 0
            progress = 0
            output = args.output/(path.name.removesuffix('.rawdata.fastq')+'.filtered.fastq')
            design = FILE_DESIGNS[path.name]
            print('Starting', path.name, flush=True)
            with output.open('xb') as output_handle:
                for (header, sequence, raw), read in zip(read_fastq(path), reads, strict=True):
                    assert sequence == read.sequence
                    call = None
                    try:
                        alignment = app.best_orientation_alignment(reference, read, 0, cut, 30, engine)
                        reason = rejection_reason(alignment, read.mean_quality)
                    except app.AlignmentResourceLimit:
                        reason = 'resource'
                    assessable = reason is None
                    keep = True
                    if not assessable:
                        reason = 'keep_not_assessable_' + reason
                    else:
                        call = app.call_indels(alignment, cut, 30)
                        accepted_outcomes[call['effect']] += 1
                        if design == 'negative_control':
                            keep, reason = False, 'remove_EMX1_signal_in_negative_control'
                        else:
                            expected_sequence, count, _, _ = expected[design]
                            keep = expected_target_indels(reference, call['events'], expected_sequence, count)
                            reason = 'keep_expected_target_indel' if keep else 'remove_unexpected_target_indel'
                        if keep:
                            kept_assessable += 1
                        else:
                            removed_outcomes[call['effect']] += 1
                    counts[reason] += 1
                    if keep:
                        output_handle.write(raw)
                    writer.writerow((path.name, header, 'keep' if keep else 'reject', reason,
                                     assessable, call['net_length'] if call else '',
                                     json.dumps(call['events'], separators=(',', ':')) if call else ''))
                    progress += 1
                    if progress % 2000 == 0:
                        print(f'  {progress}/{len(reads)}', flush=True)
            assert sha256(path) == input_hash, f'Input changed: {path}'
            retained = sum(n for reason, n in counts.items() if reason.startswith('keep_'))
            item = {'input_file': path.name, 'output_file': output.name, 'expected_design': design,
                'input_sha256': input_hash, 'output_sha256': sha256(output),
                'total': len(reads), 'retained': retained, 'removed': len(reads)-retained,
                'retained_percent': round(100*retained/len(reads), 2),
                'original_bytes': path.stat().st_size, 'filtered_bytes': output.stat().st_size,
                'assessable_before': sum(accepted_outcomes.values()), 'assessable_retained': kept_assessable,
                'outcomes_before': dict(accepted_outcomes), 'removed_outcomes': dict(removed_outcomes), 'reasons': dict(counts)}
            manifest['files'].append(item)
            (args.output/'filtering_manifest.json').write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf-8')
            print(json.dumps({k:item[k] for k in ('input_file','retained','removed','filtered_bytes','assessable_retained')}), flush=True)
    lines = ['# Target-region filtered FASTQs with background noise retained', '', manifest['method'], '',
        'The original ±30-base target window and app acceptance filters were used. An assessable positive read is removed only when its target-region indels differ from the expected design. Substitutions anywhere and indels outside that window are retained. Nonspanning, low-quality, ambiguous and otherwise unassessable reads are retained unchanged; they are not assumed to carry the expected allele.', '',
        'The JUNK file preserves the original noisy negative control, removing only reads accepted as EMX1 target signal.', '',
        'Original read sequences, headers, quality strings, ordering and record bytes are preserved. No trimming, correction, resynthesis or duplication is performed.', '',
        '**Selection bias:** these files were selected using the app and known designs. They are controlled workflow datasets, not an independent test of this caller\'s accuracy or real Nanopore error rates. Original FASTQs remain available for those tests.', '',
        '| File | Original reads | Retained | Removed | Retained % | Size (decimal MB) | Assessable retained |',
        '|---|---:|---:|---:|---:|---:|---:|']
    for item in manifest['files']:
        lines.append(f"| {item['output_file']} | {item['total']:,} | {item['retained']:,} | {item['removed']:,} | {item['retained_percent']}% | {item['filtered_bytes']/1000000:.3f} | {item['assessable_retained']:,} |")
    (args.output/'README.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')


if __name__ == '__main__':
    main()
