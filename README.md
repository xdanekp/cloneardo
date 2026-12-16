# Cloneardo

Cloneardo is a web app for screening single-cell clones after CRISPR editing. It uses Nanopore amplicon reads to identify insertions and deletions near the cut site, measure their frequencies, and distinguish in-frame edits from frameshifts in coding targets.

[Open Cloneardo](https://cloneardo.sabatinisuite.com/) | [How it works](https://cloneardo.sabatinisuite.com/how-it-works) | [Licenses](THIRD_PARTY_LICENSES.md) | [Citing Cloneardo](CITATION.cff)

## Analyze clones

1. Paste the unedited reference sequence for the PCR amplicon. An amplicon of about 1 kb with the cut site near the middle gives the mapper sequence on both sides of the edit.
2. Enter a 20-base SpCas9 guide without its PAM (RNA U or DNA T is accepted). The cut position is calculated automatically from a unique match on either reference strand. A missing, unmatched or repeated guide produces an input error; the app never substitutes the reference midpoint.
3. Upload one uncompressed Nanopore FASTQ file per clone. All clones in the batch share the same reference and settings.
4. Select **Run analysis** and keep the tab open. Compare samples in the batch summary, then select **Show details** on any clone to inspect its alleles and alignments directly beneath its row. Several clones can stay expanded for comparison.

To explore the readout before uploading data, select **Run demo** for a four-clone demo.

## Read the results

**Read retention** is the percentage of input reads accepted for analysis. Cloneardo filters FASTQ reads by mean quality (default Q7) and looks for a pair of reference sequences flanking the cut to place each read.

**Allele frequency** is the percentage of all accepted reads assigned to an allele. Accepted reads with ambiguous assignments stay in the denominator. The default readout lists supported alleles at frequencies of 5% or higher.

**Potential KO** flags a clone that passes the read-support and quality checks and has a frameshift in every allele meeting the screening threshold. A functional knockout requires independent confirmation.

Unsupported sequence symbols, including IUPAC ambiguity codes other than N, produce an input error; bases are never silently deleted. Allele discovery pools shared indel evidence across substitution-noisy reads and can form strongly supported insertion consensuses. Equally good allele assignments remain unassigned. Target-like reads with uncertain placement and incomplete candidate discovery can require review even when the accepted reads alone look like a KO. Results identify the corrected engine as `anchored_edlib_v2`.

The priority is reliable major-allele screening. N-containing target sequences remain unassigned and cannot seed an allele; if they could conceal an allele at the 5% screening floor, the sample requires review. Minor uncertain evidence is not rescued into additional allele calls. Decimal percentage thresholds include exact ties. Invalid numeric settings and multiple reference FASTA records produce errors. A UTF-8 BOM or leading header whitespace does not bypass FASTQ quality filtering.

Interrupted status checks reconnect to the existing analysis. Uploads can continue beyond 60 seconds while data is moving; stalled uploads and missing server acknowledgements still time out.

Clearing or entering an invalid screening threshold immediately changes the verdict to **Check screening settings**, including exports. Alignment views start centered on the cut and can be scrolled with the keyboard. Large replacement previews retain the exact net length but report event details and total indel size as unknown (`null`, with `events_complete: false`).

CSV exports start with one **Analysis parameters** block, followed by one column per file. The batch CSV keeps the reported indels and their frequencies; the detailed allele CSV also includes the existing allele rows. Clone metadata, read totals, verdicts and diagnostic rows are omitted from CSV and remain available in the JSON export.

Shared settings appear only once. Settings that differ between clones are marked **Varies by clone; see JSON export**, and per-clone candidate counts are omitted. Text cells that could be interpreted as spreadsheet formulas are prefixed with an apostrophe; numeric indel lengths remain numbers.

API requests accept one `fastq` file per analysis. Empty or invalid FASTA records, mismatched FASTQ `+` titles, and multiple uploaded files produce errors. Oversized inline form fields return JSON with HTTP 413; use a file upload for larger read sets. The quality range is Q0–Q93 in both the form and API.

The API retains the optional `cut_site` override for explicit targeting, other nuclease models and benchmarks. Coordinates count the first reference base as 1; an explicit coordinate takes precedence over the guide. This override is not part of the web form.

## Run the web app locally

From the repository directory, use a Python 3.13 environment to install the dependencies and start the server.

```sh
python -m pip install -r requirements.txt
python app.py
```

Open [Cloneardo on localhost](http://localhost:5000/) in your browser.

## Hosted job recovery and retention

The Worker configuration includes an `AnalysisJobs` Durable Object (`JOBS`, migration `v3`) that stores accepted asynchronous uploads and finished results outside the analysis container. It replays a queued or interrupted job after a restart using the same identifier, and reconnects after a lost submission acknowledgement. These changes require deployment of both the Worker and container; they cannot recover jobs lost before the durable gateway was installed.

At most nine jobs are admitted at once. Pending uploads are retained for recovery for at most 24 hours and deleted after completion or expiry. Finished results expire after one hour, with at most 32 retained. Expiry is enforced by alarms and requests, including GET. Uploads are limited to 100 MiB and stored results to 16 MiB; oversized results return an explicit failure. An incoming upload interrupted before the server acknowledges it still needs resubmission. The synchronous `/api/analyze` endpoint does not provide job recovery.

Successful hosted analyses save opaque usage receipts before acknowledging completion. Failed delivery is retried with backoff until acknowledged, including across restarts and job expiry. The counter deduplicates by sample ID. Receipts contain a random sample ID, an optional random batch ID and month; they contain no sequences or filenames.

Running Flask directly uses a single-process, in-memory job queue and does not provide restart recovery. Its optional usage sender (`CLONEARDO_USAGE=1`) stores failed receipts in SQLite. Set `CLONEARDO_USAGE_OUTBOX` to a writable persistent file for local restart recovery; its default temporary directory will not survive replacement of an ephemeral container. The hosted gateway handles receipts separately and disables that local sender.

## Private issue reporting

The footer's **Report an issue** form can send text-only reports to a separate private GitHub repository. It is **disabled by default**. Follow the [issue-reporting setup guide](docs/issue-reporting.md) to create the private inbox, configure Cloudflare Turnstile and add the scoped credentials. Running Flask directly always leaves reporting disabled.

Reports include only the description, an optional reply email, and basic technical details if the user opts in. Analysis inputs and results are not attached. The gateway verifies Turnstile and repository privacy, applies durable rate limits, and uses report identifiers to reconcile interrupted deliveries. The setup guide explains retention, notifications and recovery limits.

## Run tests

On Windows, prepare an isolated Python environment:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

With Node.js 24 available, run both suites from the repository:

```powershell
.\scripts\test.ps1
```

If Windows execution policy prevents running this helper, run the two commands directly without changing system policy:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
node --test tests/test_results.cjs tests/test_worker.mjs tests/test_issue_reports.mjs
```

Create your own Python environment and install Node.js before running the tests. The test script can also find a portable Node runtime through `.test-deps/node-path.txt` if Node is not on PATH. Local environments and `.test-deps` are ignored by Git and are not included in a fresh checkout. No Docker or Cloudflare login is needed for these suites.

To run the suites separately on any platform with Python dependencies and Node installed:

```sh
python -m unittest discover -s tests -p "test_*.py"
npm test
```

The JavaScript tests use Node's built-in test runner and need no npm dependencies. Install deployment tooling with `npm ci`; it is not needed to test the Flask app or browser logic. Gunicorn is the Linux production server; use `python app.py` for local Windows development.

The correctness regressions cover input preservation, ambiguous targeting, repeated anchors, boundary indels and noisy allele discovery. Reproduce the 36-case known-truth panel with `python tests/benchmark_correctness.py --output .test-deps/correctness-benchmark.json`; optionally pass `--baseline path/to/previous/anchored_engine.py`. The [validation snapshot](tests/data/correctness_validation.json) records results and limitations, including comparison on 11 sequencing files. It is a dated check of this version, not a general accuracy guarantee. The original sequencing files are not included in the repository.

The [second-audit validation](tests/data/medium_correctness_validation.json) records the follow-up fixes and repeat checks. Deployment CI runs both test suites and checks the example's WT, -1 and +2 allele calls, including a regression that rejects an all-WT result with unchanged read totals.

The [third-audit validation](tests/data/third_audit_validation.json) records API, export, accessibility and job-recovery checks and their limits. Worker recovery tests simulate persistent storage, container restarts and missing acknowledgements; they do not require a Cloudflare account.

Benchmarks compare complete isolated Git snapshots, including the historical engine and presentation modules. Choose an available revision from `git log` explicitly; there is no hardcoded historical default:

```sh
python tests/benchmark_optimization.py test_data/synthetic_reads.fastq --reference test_data/reference.fasta --cut-site 62 --baseline-ref HEAD --require-match --output comparison.json
python tests/benchmark_large_upload.py --baseline-ref HEAD --require-match --output large-upload.json
```

`HEAD` compares the working tree with its latest commit. Use `--profile` instead of `--baseline-ref` for a current-only profile. The retained `benchmark_fast_alignment.py` command delegates to this full-pipeline benchmark. `benchmark_synthetic_controls.py --inputs PATH --designs PATH --cut-site POSITION --output DIRECTORY` audits available sequencing files and perfect designed alleles on both strands; `--only WT D1 D3` restricts the sequencing files. It writes the actual live-engine results, including unassigned reads. Local sequencing inputs are not shipped with this repository.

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
