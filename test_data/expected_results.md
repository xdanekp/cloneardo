# Synthetic Test Dataset

Use these app settings for a simple sanity check:

- Reference: `test_data/reference.fasta`
- Guide: `test_data/guide.txt`
- FASTQ: `test_data/synthetic_reads.fastq`
- Min read Q: `7`
- Min allele %: `1`

The guide sequence starts at reference base 45 using 1-based coordinates. The expected Cas9 cut site is base 62 using the app's 1-based coordinate display.

The FASTQ contains 10 total reads:

- 2 high-quality WT sense reads
- 2 high-quality `-1` deletion sense reads
- 1 high-quality `-1` deletion antisense read
- 2 high-quality `+2` insertion sense reads
- 1 high-quality `+2` insertion antisense read
- 1 low-quality WT read
- 1 low-quality `-1` deletion read

With `Min read Q = 7`, the two low-quality reads should be filtered out. The 8 remaining good reads should group as:

- WT-like: 2 reads, 25%
- `-1` deletion: 3 reads, 37.5%, frameshift
- `+2` insertion: 3 reads, 37.5%, frameshift

Both edited alleles are frameshift-compatible because `1` and `2` are not divisible by `3`. The sample verdict is **Low read support** because eight accepted reads do not meet the default 100-read screening requirement. The live anchored engine has no indel-window setting.
