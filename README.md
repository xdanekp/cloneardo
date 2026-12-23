# Cloneardo

**Rapid genotyping of CRISPR-Cas9-edited cell lines using Nanopore sequencing.**

Cloneardo is a web-based tool for screening CRISPR-edited clones and identifying promising knockout candidates. Upload Nanopore amplicon sequencing reads to identify insertions and deletions, examine allele frequencies, and compare editing outcomes across multiple clones in an interactive overview.

[Open Cloneardo](https://cloneardo.sabatinisuite.com/) | [How it works](https://cloneardo.sabatinisuite.com/how-it-works) | [Licenses](THIRD_PARTY_LICENSES.md) | [Citation](CITATION.cff)

## Try it

Select **Run demo** in the web app to explore four example clones without uploading data.

## What you need

- The unedited reference sequence for your PCR amplicon, as plain sequence or a single FASTA record.
- A **20-base SpCas9 guide sequence without its PAM**. Both RNA U and DNA T are accepted.
- One **uncompressed Nanopore FASTQ file per clone**, with all clones in a batch sharing the same reference and guide.

Include enough reference sequence on both sides of the expected edit to place the reads reliably. The guide must identify a unique target in the reference; Cloneardo checks both strands.

## Analyze your clones

1. Paste your reference sequence and guide RNA into **Analysis settings**.
2. Add your FASTQ files by dragging them into the upload box or selecting **browse files**.
3. Review **Analysis parameters** if needed. The defaults use a minimum mean read quality of Q7, a minimum allele frequency of 5%, and all reads.
4. Select **Run analysis** and keep the page open while the samples are processed.
5. Compare clones in the **Batch summary**. Select **Show details** to expand a clone's allele frequencies and alignments beneath its row. Multiple clones can remain open for comparison.

Analysis settings collapse when a run starts. Select the banner to reopen them.

## Understand the results

Cloneardo prioritizes supported major alleles. It distinguishes frameshift edits, in-frame edits and WT-like alleles, while retaining uncertain or unassigned reads in the frequency denominator.

- **Read retention** shows the proportion of input reads accepted for analysis.
- **Allele frequency** is the proportion of all accepted reads assigned to a particular allele.
- **Potential KO** identifies clones that pass the support and quality checks and have frameshift-compatible edits in every allele meeting the screening threshold.
- **Review needed** indicates that uncertainty prevents a confident screening result. Inspect the read support and individual alignments before selecting the clone.

The batch screening controls let you adjust the supported-allele threshold and minimum accepted read count. By default, screening considers alleles at or above 5% and requires at least 100 accepted reads. These controls are separate from the analysis parameter that controls allele discovery and display.

**Potential KO is a screening result, not confirmation of a functional knockout.** Frame interpretation is relevant to coding targets. Confirm promising candidates with appropriate independent validation. The analysis does not establish chromosome phase or ploidy, and uncertain minor alleles may remain unresolved.

See [How it works](https://cloneardo.sabatinisuite.com/how-it-works) for the analysis method, interpretation and scientific references.

## Export your results

Download results for the whole batch or an individual clone:

- **CSV** starts with shared analysis parameters, followed by the reported indels and their frequencies for each file.
- **JSON** retains the detailed analysis results, read counts, screening results and settings.

Export the results you want to keep before leaving the page.

## Run locally

You can also run Cloneardo on your own computer. From a copy of this repository, use Python 3.13 in a virtual environment and run:

```sh
python -m pip install -r requirements.txt
python app.py
```

Then open [localhost:5000](http://localhost:5000/) in your browser.

## Scientific credits and citation

For research using Cloneardo, cite the software using [CITATION.cff](CITATION.cff) and record the version or commit used. Cite the applicable library papers as well:

- **Edlib**, used for edit-distance assignment: Šošić, M. and Šikić, M. (2017). *Edlib: a C/C++ library for fast, exact sequence alignment using edit distance.* Bioinformatics 33, 1394–1395. [doi:10.1093/bioinformatics/btw753](https://doi.org/10.1093/bioinformatics/btw753).
- **Biopython**, used for indel evidence and alignment displays: Cock, P. J. A. et al. (2009). *Biopython: freely available Python tools for computational molecular biology and bioinformatics.* Bioinformatics 25, 1422–1423. [doi:10.1093/bioinformatics/btp163](https://doi.org/10.1093/bioinformatics/btp163).
- **Gotoh global alignment**, selected by the configured Biopython aligner: Gotoh, O. (1982). *An improved algorithm for matching biological sequences.* Journal of Molecular Biology 162, 705–708. [doi:10.1016/0022-2836(82)90398-9](https://doi.org/10.1016/0022-2836(82)90398-9).
- **Parasail**, used by retained offline affine helpers, not by the active web engine: Daily, J. (2016). *Parasail: SIMD C library for global, semi-global, and local pairwise sequence alignments.* BMC Bioinformatics 17, 81. [doi:10.1186/s12859-016-0930-z](https://doi.org/10.1186/s12859-016-0930-z).

Edlib builds on Myers's bit-vector method and Ukkonen-style banding, described in its paper. Cloneardo's anchor placement, pooled candidate discovery, screening and UI code combine these libraries; these underlying library algorithms are not claimed as original Cloneardo methods.

## License

[MIT license](LICENSE) | [Third-party notices](THIRD_PARTY_LICENSES.md)

The MIT license covers original Cloneardo code and documentation. Dependencies and bundled third-party assets retain their own licenses and notices, documented in the inventory above.
