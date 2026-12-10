"""Compatibility entry point for full-pipeline performance comparisons.

The retired affine-only benchmark could not measure the live anchored engine.
Use the explicit baseline/reference options in benchmark_optimization.py.
"""
from benchmark_optimization import main

if __name__ == '__main__':
    main()
