# Third-party dependencies and licenses

This inventory describes the **root Cloneardo web app**, its Cloudflare deployment, retained offline helpers and bundled assets. Reviewed **2026-12-10** against the source, [requirements.txt](requirements.txt), [package-lock.json](package-lock.json), locally installed packages, a freshly generated Worker bundle, [Dockerfile](Dockerfile) and upstream license notices. It is not a deployment lockfile: most Python requirements are ranges, and the installed packages and native components on a hosting service can differ. The deployed container and deployed Worker were not inspected. See the [dated audit record](tests/data/license_review_2026-12-10.json) for evidence and limits.

Original Cloneardo code and documentation use the [project MIT license](LICENSE). Dependencies retain their own terms. Updating the mapper, frequency settings or UI color scheme does not change those licenses. Preserve dependency notices when distributing the corresponding code, packages or assets.

## Active analysis and web service

| Component | Requirement | License and source | Role |
| --- | --- | --- | --- |
| Edlib | `==1.3.9.post1` | MIT; [retained notice](licenses/Edlib-MIT.txt), [upstream](https://github.com/Martinsos/edlib/blob/master/LICENSE) | Edit-distance assignment to supported alleles; v2 gap-free anchor searches are project Python code. |
| Biopython | `>=1.85,<2.0` | Biopython License Agreement; some individual files also offer BSD-3-Clause. [Retained notice](licenses/Biopython.txt), [upstream](https://github.com/biopython/biopython/blob/master/LICENSE.rst) | Supported-allele descriptions; also used by retained helpers and experimental-data scripts. |
| Flask | `>=3.0,<4.0` | BSD-3-Clause; [license](https://github.com/pallets/flask/blob/main/LICENSE.txt) | HTTP endpoints, templates and job status API. |
| Gunicorn | `>=21.2,<23.0` | MIT; [22.0.0 license](https://github.com/benoitc/gunicorn/blob/22.0.0/LICENSE) | Linux deployment command in Procfile, using one process and four threads. |
| NumPy | `>=1.24,<3.0` | BSD-3-Clause for NumPy itself, with additional bundled-component notices; [upstream license](https://github.com/numpy/numpy/blob/main/LICENSE.txt) | Biopython dependency and retained affine helper calculations. |

The project-local Windows test environment rechecked on 2026-12-10 contains Edlib 1.3.9.post1, Biopython 1.88, Flask 3.1.3, Gunicorn 22.0.0, NumPy 2.5.5, Parasail 1.3.4, Blinker 1.9.0, Click 8.5.1, itsdangerous 2.2.0, Jinja2 3.1.6, MarkupSafe 3.0.4, packaging 26.4 and Werkzeug 3.1.9. Package license files are present for all of these except the installed Edlib wheel, whose notice is supplied by `licenses/Edlib-MIT.txt`. NumPy retains additional component notices, and Werkzeug retains its debugger icon notice. These observations describe local installed packages, not the production container.

The active v2 engine uses project code for gap-free anchor placement, Biopython for indel evidence alignment, and Edlib for supported-allele assignment. Frequency-scaled discovery, bounded candidate selection, read accounting and presentation are project code that calls these libraries. Biopython's overall custom license should not be described as blanket BSD licensing; use the retained notice and individual file headers.

The [README scientific credits](README.md#scientific-credits-and-citation) and public methods page cite Edlib (Šošić and Šikić, 2017), Biopython (Cock et al., 2009), Gotoh (1982), and Parasail (Daily, 2016, for retained helpers). The current Biopython configuration reports the Gotoh global alignment algorithm. Edlib's paper explains its Myers bit-vector and Ukkonen-style banding foundations. Bibliographic credit does not replace retaining the software license texts.

Keep acknowledgments factual. Biopython's agreement restricts use of copyright-holder and contributor names in advertising without permission; BSD clauses also restrict endorsement. Parasail has a separate restriction on use of the Battelle name. These credits do not claim affiliation, sponsorship or endorsement by dependency authors.

## Retained affine helpers

| Component | Requirement | License and source | Role |
| --- | --- | --- | --- |
| Parasail Python bindings | `>=1.3.4,<2.0`; local 1.3.4 | Battelle BSD-style terms, including a citation condition; [retained COPYING](licenses/Parasail.txt), [upstream](https://github.com/jeffdaily/parasail-python/blob/master/COPYING) | Imported by `fast_alignment.py` for retained offline tools and tests. |
| Parasail native library | Supplied with the selected wheel; local Windows library reports 2.6.1 | Battelle terms; [upstream license](https://github.com/jeffdaily/parasail/blob/master/LICENSE.md) | Loaded in-process by the Python bindings. |

`app.py` still attempts to import the old helper module at startup, so an installed Parasail library may be loaded. It is **not selected or invoked by active read analysis**, and there is no legacy-engine fallback or engine selector. It remains in the requirements for the retained tools.

The Parasail notice includes the following reference for redistributions and publications based on its use:

Daily, Jeff (2016). *Parasail: SIMD C library for global, semi-global, and local pairwise sequence alignments.* BMC Bioinformatics 17, 81. [doi:10.1186/s12859-016-0930-z](https://doi.org/10.1186/s12859-016-0930-z).

## Transitive web dependencies

These libraries are resolved by Flask/Gunicorn and are not independently pinned in this repository. The license files shipped with the installed versions remain authoritative for those copies.

| Component | License | Upstream notice |
| --- | --- | --- |
| Blinker | MIT | [LICENSE.txt](https://github.com/pallets-eco/blinker/blob/main/LICENSE.txt) |
| Click | BSD-3-Clause | [LICENSE.txt](https://github.com/pallets/click/blob/main/LICENSE.txt) |
| itsdangerous | BSD-3-Clause | [LICENSE.txt](https://github.com/pallets/itsdangerous/blob/main/LICENSE.txt) |
| Jinja2 | BSD-3-Clause | [LICENSE.txt](https://github.com/pallets/jinja/blob/main/LICENSE.txt) |
| MarkupSafe | BSD-3-Clause | [LICENSE.txt](https://github.com/pallets/markupsafe/blob/main/LICENSE.txt) |
| Werkzeug | BSD-3-Clause | [LICENSE.txt](https://github.com/pallets/werkzeug/blob/main/LICENSE.txt) |
| packaging, when required by the installed Gunicorn version | Apache-2.0 or BSD-2-Clause | [LICENSE](https://github.com/pypa/packaging/blob/main/LICENSE), [Apache terms](https://github.com/pypa/packaging/blob/main/LICENSE.APACHE), [BSD terms](https://github.com/pypa/packaging/blob/main/LICENSE.BSD) |

## Native binary notices

NumPy wheels can include other libraries. The checked local Windows wheel's LICENSE.txt identifies dynamically linked OpenBLAS and additional component notices. A Linux deployment can have a different binary composition. Retain the notices shipped with the actual distributed wheel; this table is not a complete binary inventory.

| Possible component | License reference |
| --- | --- |
| OpenBLAS | BSD-3-Clause; [upstream license](https://github.com/OpenMathLib/OpenBLAS/blob/develop/LICENSE) |
| GCC `libgfortran` | GPL-3.0 with GCC Runtime Library Exception; [GPL text](https://github.com/gcc-mirror/gcc/blob/master/COPYING3), [exception](https://github.com/gcc-mirror/gcc/blob/master/COPYING.RUNTIME) |
| GCC `libquadmath` | LGPL-2.1-or-later; [upstream COPYING.LIB](https://github.com/gcc-mirror/gcc/blob/master/libquadmath/COPYING.LIB) |

## Cloudflare deployment and JavaScript tooling

The analysis UI uses local JavaScript. When private issue reporting is configured and a visitor opens its form, the browser loads Cloudflare's hosted Turnstile script from `challenges.cloudflare.com`. Turnstile is an external service, not a bundled library covered by Cloneardo's MIT license; see the [Turnstile documentation](https://developers.cloudflare.com/turnstile/) and [Cloudflare service terms](https://www.cloudflare.com/terms/). Reporting also uses GitHub's authenticated Issues API. Neither service's implementation is copied into this repository. This reporting-service note was added on 2026-12-15; it does not extend the earlier container audit.

The deployment has npm dependencies. Versions and license expressions below come from the committed lockfile.

| Component | Locked version | License and source | Role |
| --- | --- | --- | --- |
| `@cloudflare/containers` | 0.3.7 | MIT OR Apache-2.0; [MIT notice](licenses/Cloudflare-MIT.txt), [upstream](https://github.com/cloudflare/containers/blob/main/LICENSE-MIT) | Imported by the deployed Worker. Cloneardo retains the MIT notice for this dual-licensed component. |
| Wrangler | 4.170.0 | MIT OR Apache-2.0; [upstream](https://github.com/cloudflare/workers-sdk/blob/main/LICENSE-MIT) | Development and deployment CLI; not copied into the Flask container. |
| Miniflare / workerd | 5.20261129.0-beta / 1.20261129.1 | MIT / Apache-2.0; [Miniflare source](https://github.com/cloudflare/workers-sdk/tree/main/packages/miniflare), [workerd license](https://github.com/cloudflare/workerd/blob/main/LICENSE) | Transitive local development runtime. |
| Sharp | 0.35.5 | Apache-2.0; [license](https://github.com/lovell/sharp/blob/main/LICENSE) | Transitive development dependency. Platform packages also carry native-library licenses. |
| Sharp/libvips platform packages | See lockfile | Includes LGPL-3.0-or-later, sometimes combined with Apache-2.0 and MIT; [libvips licensing](https://www.libvips.org/), [Sharp installation](https://sharp.pixelplumbing.com/install/) | Optional platform binaries used by tooling, not imported by the application Worker or copied into the Flask image. |

The lockfile contains 134 dependency entries, including alternative platforms. Their declared license expressions are MIT, Apache-2.0, ISC, BSD-2-Clause, BSD-3-Clause, 0BSD, CC0-1.0, MIT OR Apache-2.0, and LGPL-containing expressions. This is package metadata, not a verification of every package's contents or bundled native code. Preserve the actual installed packages' license and NOTICE files when redistributing them. Redistributing LGPL binaries can require corresponding source and compliance with replacement/relinking conditions; merely naming the license is not sufficient. Using these tools does not itself relicense Cloneardo's original code.

The Containers 0.3.7 npm archive contains no file named LICENSE, COPYING or NOTICE. Its upstream MIT notice is retained locally and in a preserved legal comment in `cloudflare/worker.js`. The 2026-12-10 Wrangler dry-run bundle retains the full notice. Deployment CI checks the generated bundle with `scripts/check_worker_notices.cjs`; a missing or incomplete notice fails the check. This verifies the new local build, not a previously deployed artifact.

## GitHub navigation icon

`static/github-mark-white.svg` is the unmodified white Invertocat from [GitHub's official logo archive](https://brand.github.com/GitHub_Logos.zip), retrieved 2026-12-14. It is used only as a navigation link to the Cloneardo repository, as permitted by the [GitHub brand guidelines](https://brand.github.com/foundations/logo). The GitHub marks remain GitHub, Inc.'s trademarks and copyrighted artwork; this asset is not covered by Cloneardo's MIT license and does not imply endorsement.

## Bundled font asset and development tools

The historical `static/fonts/cloneardo-metrics.ttf` subset is derived from Microsoft Cascadia Code, renamed Cloneardo Metrics, and distributed under the **SIL Open Font License 1.1**. Its license still applies even though the current interface no longer loads this asset. See the [full font notice](static/fonts/OFL.txt) and [source/build description](static/fonts/README.md). The UI now uses the system Segoe UI/Arial/sans-serif stack; those system fonts are not bundled by the app.

`tests/build_metrics_font.py` uses FontTools ([MIT license](https://github.com/fonttools/fonttools/blob/main/LICENSE)) only when manually rebuilding the old font. `output/pdf/create_cloneardo_pipeline.py` uses Matplotlib ([Matplotlib license agreement](https://github.com/matplotlib/matplotlib/blob/main/LICENSE/LICENSE)) to generate the workflow figure. Neither is an application requirement. The charts are project JavaScript/SVG/canvas code. Node.js runs tests and deployment tooling, not the Flask application.

The retained workflow PDF embeds subsets of Arial and Arial Bold. Both embedded fonts have OS/2 `fsType=8` (editable embedding). These are document font subsets, not MIT-licensed font assets or web fonts. Microsoft's [font redistribution guidance](https://learn.microsoft.com/en-us/typography/fonts/font-faq) distinguishes permitted document embedding and CSS font stacks from redistribution of font files. The original font installation's entitlement was not independently verified.

Historical benchmark scripts invoke Git as a separate executable. Git is not bundled or imported by the app; its own [GPL-2.0 notice](https://github.com/git/git/blob/master/COPYING) applies to the Git distribution. No tracked application script invokes minimap2 or samtools.

## Retained notices and scope

[licenses/README.md](licenses/README.md) records the provenance of the Edlib, Biopython and Parasail notices. They are retained without changing upstream copyright or license terms. Other dependency notices remain in their installed distributions.

On 2026-12-10, the retained Edlib, Biopython, Parasail, Cloudflare MIT and Cascadia OFL texts matched their linked upstream texts after whitespace normalization. The bundled numeral font's primary names are Cloneardo Metrics, not the reserved Cascadia Code name. The project owner confirmed that the illustrations and datasets are their own work. This records the owner's provenance statement; it does not relicense bundled third-party fonts or dependencies.

The public app exposes the inventory and retained notices through `/third-party-licenses`, linked from the methods page and the shared site footer. These routes serve local files and do not depend on GitHub repository visibility.

Before redistributing a built container or Worker bundle, inspect that exact artifact: retain Python package license files, native-library notices and any required source/relinking materials, and include notices for bundled Worker code. The `python:3.13-slim` base image also contains CPython and Debian packages under their respective licenses; it is not covered solely by this project's MIT license. No deployed image digest, full OS package inventory, or binary-source compliance check is claimed here.

This inventory excludes local virtual environments, external FASTQ datasets and benchmark output directories. The project MIT license does not purport to relicense those materials or any third-party component.
