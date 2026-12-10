# Figure caption

**Cloneardo workflow and target-anchored allele assignment.**
**(A) Clone analysis.** Quality-filtered reads must span the cut site. Net indel length determines the frame call. Allele frequencies use all accepted reads as the denominator.
**(B) Target-anchored mapping.** Two flanking anchors delimit the read sequence used for allele assignment. Recurrent variants and the reference form the candidate set. Reads with tied or poor matches remain unassigned. The drawings and bar proportions are illustrative.

# Source-verified technical notes

- The diagram describes the active `anchored_edlib_v1` engine in `app.py`, `anchored_engine.py` and `anchored_results.py`. File hashes and the repository commit are saved in `cloneardo_pipeline_provenance.json`.
- The mapper is **not** restricted to 200 bp. It preferentially searches proximal anchors, then moves outward as needed; the initial reference span including both anchors is 80 bp. The 640-bp bound refers to the configured anchor offsets, not the maximum total extracted span. Reference boundaries and usable-anchor availability also constrain searching.
- Left anchors are searched before right anchors within each orientation. The first acceptable left hit is used; the first acceptable right hit must occur after that left hit. The code does not exhaustively optimise over all anchor-pair combinations.
- Anchor candidates must occur exactly once in the reference; candidates with a single nucleotide occupying 70% or more of the 20-base anchor are excluded. Exact read matches must be unique. Approximate matches use Edlib HW, followed by a gap-free global check; separated equally good placements are rejected. Both valid orientations lead to rejection rather than an arbitrary strand choice.
- FASTA reads have no Phred scores and bypass the quality filter. With no guide or explicit cut coordinate, the current app falls back to the reference midpoint. The publication workflow assumes a supplied guide or cut site. Optional subsampling is performed after quality filtering, with random seed 0; it is disabled by default.
- Let `F` be the requested reporting fraction and `N` the number of informative reads. Discovery uses `f = min(F, 0.05)`. Minimum exact seed support is `max(3, ceil(0.06*f*N))`, except that the minimum count is 1 when `N < 100`. At default `F = 0.05`, the fractional seed threshold is 0.003, or 0.3% of informative reads. This seed threshold is distinct from the 5% reporting floor.
- The ranked-variant limit is 32 at the default floor, increases as F decreases, and is capped at 512. The WT candidate is added separately. Non-WT candidates must have enough exact seed support, and candidates outside a read's extracted reference interval are not compared with that read. Omitted candidate counts are reported.
- For extracted read-core length `L`, the edit-distance budget is `max(3, ceil(0.08*L))`. Insertions, deletions and substitutions contribute to this distance. No full-read-to-reference affine alignment is required for routine assignment.
- Variant description and display use a separate Biopython global affine alignment where necessary (match 2, mismatch -3, gap-open -6, gap-extension -0.1). This description step is not the read-assignment mapper. Substitution-only candidates may be classified WT-like because no indel is present; WT-like does not imply exact nucleotide identity.
- Sequence evidence suggesting reverse-complement structure, or structure exceeding the description budget, is flagged unresolved. The tool does not reconstruct or validate inversion/translocation histories. Unresolved means an assigned allele lacks a confident structural/frame description; unassigned means an informative read lacks a unique acceptable candidate assignment. These states are not interchangeable with rejected or WT reads.
- Per-read resource guards include read length <=250,000 bases and extracted core length <=20,000 bases. Quality rejection, failure to obtain valid anchors, and resource exclusion occur before the informative denominator. Optional sampling exclusions are accounted for separately. These exceptional resource branches are omitted from the main schematic for readability.
- Actual screening defaults to a 5% major-allele floor and at least 100 informative reads. No major allele, >25% unassigned reads, or a major unresolved allele triggers review. Only major frameshift alleles yield **Potential KO**. Major frameshift plus WT-like/in-frame alleles yield the UI label **Heterozygous**; this is a screening label, not demonstrated diploid zygosity. Other states are WT-like or no frameshift detected. Functional knockout requires independent biological validation.
- The minimum allele-frequency setting affects candidate discovery and displayed allele groups. Screening defaults to a separate 5% floor; the batch donut uses its own >5% display rule. Neither display filter changes the informative-read denominator.

# Files and editing

- `cloneardo_pipeline.svg`: editable vector, with live Arial text.
- `cloneardo_pipeline.pdf`: vector PDF with embedded TrueType fonts.
- `cloneardo_pipeline.png`: 600-dpi export, 4320 x 3300 pixels.
- `create_cloneardo_pipeline.py`: reproducible Matplotlib drawing source.

The figure is 182.88 x 139.70 mm and is intended for full-width placement. Do not reduce it to a single-column width without simplifying the annotation. No competitor figure content, logos or numerical benchmark results are reproduced.
