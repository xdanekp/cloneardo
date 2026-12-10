"""Decimal threshold comparisons without rounding displayed percentages."""
from decimal import Decimal


def meets_percent(count, total, percent):
    return Decimal(count) * 100 >= Decimal(str(percent)) * total


def meets_fraction(count, total, fraction):
    return Decimal(count) >= Decimal(str(fraction)) * total
