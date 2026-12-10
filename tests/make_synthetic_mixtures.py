"""Build reproducible 2,000-read WT/deletion mixtures from noisy filtered FASTQs.

Sampling is without replacement within each file. Separate mixtures can reuse
source reads. Complete original FASTQ records, including their quality scores,
are shuffled and copied without modification. Ratios refer to source reads,
not to the subset later accepted by an analysis program.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import random
import sys

from Bio.SeqIO.QualityIO import FastqGeneralIterator

from filter_synthetic_controls import read_fastq, sha256


VARIANTS = ('D1', 'D3', 'D10', 'D30')
PERCENTAGES = (1, 5, 10, 25, 50, 75, 99)


def mixture_selection(variant, percentage, total, pools, seed):
    if total * percentage % 100:
        raise ValueError('Read count cannot represent this percentage exactly')
    deletion_count = total * percentage // 100
    wt_count = total - deletion_count
    if deletion_count > len(pools[variant]) or wt_count > len(pools['WT']):
        raise ValueError('Not enough source reads for sampling without replacement')
    individual_seed = int.from_bytes(hashlib.sha256(f'{seed}:{variant}:{percentage}'.encode()).digest()[:8], 'big')
    rng = random.Random(individual_seed)
    selection = [(variant, i) for i in rng.sample(range(len(pools[variant])), deletion_count)]
    selection += [('WT', i) for i in rng.sample(range(len(pools['WT'])), wt_count)]
    rng.shuffle(selection)
    assert len(selection) == len(set(selection)) == total
    return selection, individual_seed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--reads', type=int, default=2000)
    parser.add_argument('--seed', type=int, default=20261110)
    args = parser.parse_args()
    if args.reads < 1:
        parser.error('--reads must be positive')
    pools, source_metadata, all_ids = {}, [], set()
    for name in ('WT', *VARIANTS):
        path = args.inputs / (name+'.filtered.fastq')
        digest = sha256(path)
        records = []
        with path.open(encoding='ascii') as handle:
            for (header, sequence, raw), biological in zip(read_fastq(path), FastqGeneralIterator(handle), strict=True):
                title, bioseq, quality = biological
                assert header == title and sequence == bioseq.upper()
                assert raw.endswith(b'\n'), 'Source record lacks a terminating newline'
                identifier = title.split()[0]
                if identifier in all_ids:
                    raise ValueError('Source pools contain overlapping or duplicated read IDs')
                all_ids.add(identifier)
                records.append((title, bioseq, quality, raw))
        assert sha256(path) == digest
        pools[name] = records
        source_metadata.append({'pool': name, 'file': path.name, 'read_count': len(records), 'sha256': digest})
    # Preflight every mixture before creating an output directory.
    for variant in VARIANTS:
        for percentage in PERCENTAGES:
            mixture_selection(variant, percentage, args.reads, pools, args.seed)
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = {'source_directory': str(args.inputs.resolve()), 'sources': source_metadata,
        'master_seed': args.seed, 'python_version': sys.version.split()[0], 'reads_per_file': args.reads,
        'sampling': 'Without replacement within each file; independent mixtures may reuse source reads; uniformly shuffle each combined sample',
        'ratio_definition': 'Exact proportions of source FASTQ records, not proportions among downstream accepted target-spanning reads',
        'record_preservation': 'Original headers, sequences, quality strings, strand orientation and raw record bytes unchanged',
        'files': []}
    parent_manifest = args.inputs/'filtering_manifest.json'
    if parent_manifest.exists():
        manifest['source_filter_manifest_sha256'] = sha256(parent_manifest)
        manifest['source_filtering_method'] = json.loads(parent_manifest.read_text())['method']
    with (args.output/'read_provenance.tsv').open('w', encoding='utf-8', newline='') as handle:
        writer = csv.writer(handle, delimiter='\t')
        writer.writerow(('mixture_file', 'read_position_1based', 'source_pool', 'source_file',
                         'source_read_index_1based', 'original_header', 'record_sha256'))
        for variant in VARIANTS:
            for percentage in PERCENTAGES:
                selection, individual_seed = mixture_selection(variant, percentage, args.reads, pools, args.seed)
                filename = f'WT_{variant}_{percentage}pct.fastq'
                path = args.output/filename
                with path.open('xb') as output:
                    for number, (source, index) in enumerate(selection, 1):
                        title, _, _, raw = pools[source][index]
                        output.write(raw)
                        writer.writerow((filename, number, source, source+'.filtered.fastq', index+1,
                                         title, hashlib.sha256(raw).hexdigest()))
                # Independent FASTQ parser verifies the actual written records,
                # sequence/quality preservation, exact count and random ordering.
                with path.open(encoding='ascii') as output:
                    parsed = list(FastqGeneralIterator(output))
                assert len(parsed) == args.reads
                assert len({r[0].split()[0] for r in parsed}) == args.reads
                for actual, (source, index) in zip(parsed, selection, strict=True):
                    assert actual == pools[source][index][:3]
                counts = Counter(source for source, _ in selection)
                deletion_count = args.reads * percentage // 100
                assert counts[variant] == deletion_count and counts['WT'] == args.reads - deletion_count
                item = {'file': filename, 'variant': variant, 'variant_percent': percentage,
                    'variant_reads': counts[variant], 'WT_reads': counts['WT'], 'total_reads': len(parsed),
                    'seed': individual_seed, 'sha256': sha256(path), 'bytes': path.stat().st_size,
                    'validated': True}
                manifest['files'].append(item)
                print(f"{filename}: {counts[variant]} {variant} + {counts['WT']} WT = {len(parsed)} reads", flush=True)
    for source in source_metadata:
        assert sha256(args.inputs/source['file']) == source['sha256'], 'Source input changed'
    assert len(manifest['files']) == 28
    (args.output/'mixture_manifest.json').write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf-8')
    lines = ['# Synthetic WT/deletion read mixtures', '',
        f"28 FASTQs, each with exactly {args.reads:,} randomly sampled reads. Source: the revised target-region-filtered FASTQs, which retain background sequencing noise. Master random seed: {args.seed}.", '',
        'Samples are drawn without replacement within each file and shuffled. Mixtures are independent: the same source read can appear in different files. Original read headers, sequences, quality strings and raw record bytes are unchanged.', '',
        'Percentages in filenames specify the deletion-source fraction. For example, WT_D1_1pct.fastq contains 1% D1 reads and 99% WT reads. These are source-read ratios; the subset accepted by an analysis program can have different ratios due to finite sampling, coverage and filtering.', '',
        'These mixtures inherit the caller/design selection used to prepare the source files. They are controlled workflow datasets, not independent estimates of accuracy on raw Nanopore data.', '',
        '| Filename | Deletion reads | WT reads | Total | Size (decimal MB) |',
        '|---|---:|---:|---:|---:|']
    for item in manifest['files']:
        lines.append(f"| {item['file']} | {item['variant_reads']:,} | {item['WT_reads']:,} | {item['total_reads']:,} | {item['bytes']/1e6:.3f} |")
    lines += ['', 'mixture_manifest.json records counts, seeds and hashes. read_provenance.tsv identifies the original source and record for every output read. All 28 files were independently parsed and checked against the selected source records.', '']
    (args.output/'README.md').write_text('\n'.join(lines), encoding='utf-8')


if __name__ == '__main__':
    main()
