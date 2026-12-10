"""API presentation of supported alleles; never recalculate frame from displayed gaps."""

from collections import Counter

from Bio.Align import PairwiseAligner
from allele_thresholds import meets_percent


def screening_result(groups, total, unassigned, min_reads=100, floor=5, requires_review=False):
    major = [g for g in groups if meets_percent(g["read_count"], total, floor)]
    effects = {g["effect"] for g in major}
    if requires_review:
        return {"label": "Review needed", "kind": "review"}
    if total < min_reads:
        return {"label": "Low read support", "kind": "review"}
    if not major or unassigned > total * 0.25 or "unresolved" in effects:
        return {"label": "Review needed", "kind": "review"}
    if effects == {"frameshift"}:
        return {"label": "Potential KO", "kind": "candidate"}
    if "frameshift" in effects and effects & {"wt", "in-frame"}:
        return {"label": "Heterozygous", "kind": "review"}
    return {
        "label": "WT-like" if effects == {"wt"} else "No frameshift detected",
        "kind": "neutral",
    }


def allele_display(reference, cut, key, effect):
    start, stop, alt = key
    lo, hi = max(0, start - 30), min(len(reference), stop + 30)
    original = reference[start:stop]
    preview = False
    no_call = "N" in original or "N" in alt
    if no_call:
        width = max(len(original), len(alt))
        core_ref, core_read = original.ljust(width, "?"), alt.ljust(width, "?")
        preview = True
    elif not original or not alt:
        core_ref = original or "-" * len(alt)
        core_read = alt or "-" * len(original)
    elif len(original) * len(alt) > 8_000_000:
        # Do not allocate an unbounded display matrix or imply a resolved structure.
        core_ref, core_read = original[:96], alt[:96]
        width = max(len(core_ref), len(core_read))
        core_ref, core_read = core_ref.ljust(width, "?"), core_read.ljust(width, "?")
        preview = True
    else:
        aligner = PairwiseAligner(
            mode="global",
            match_score=2,
            mismatch_score=-3,
            open_gap_score=-6,
            extend_gap_score=-0.1,
        )
        alignment = aligner.align(original, alt)[0]
        core_ref, core_read = alignment[0], alignment[1]
    ref = reference[lo:start] + core_ref + reference[stop:hi]
    read = reference[lo:start] + core_read + reference[stop:hi]
    events = []
    # Locate the reference boundary column-by-column, independently of event
    # grouping: a deletion still consumes every reference base across the cut.
    position, cut_index = lo, None
    if not preview:
        for column, base in enumerate(ref):
            if position == cut:
                cut_index = column
                break
            position += base != "-"
    position, index = lo, 0
    while index < len(ref):
        if ref[index] == "-" or read[index] == "-":
            insertion = ref[index] == "-"
            event_start, letters = position, []
            while index < len(ref) and (
                ref[index] == "-" if insertion else read[index] == "-"
            ):
                letters.append(read[index] if insertion else ref[index])
                position += not insertion
                index += 1
            events.append(
                {
                    "type": "insertion" if insertion else "deletion",
                    "position": event_start if insertion else event_start + 1,
                    "size": len(letters),
                    "sequence": "".join(letters),
                }
            )
        else:
            position += 1
            index += 1
    offset = max(0, min((cut_index if cut_index is not None else 48) - 48, len(ref) - 96))
    net = len(alt) - (stop - start)
    types = {e["type"] for e in events}
    kind = (
        "complex"
        if effect == "unresolved" or len(types) > 1
        else next(iter(types), "none")
    )
    if effect == "wt":
        label = "WT-like"
    elif effect == "unresolved":
        label = "Unresolved structure"
    elif len(events) == 1:
        label = f"{'+' if net > 0 else ''}{net}@{events[0]['position']}"
    else:
        label = f"complex {net:+d}@{start + 1}"
    matches = sum(a == b for a, b in zip(ref, read))
    return {
        "label": label,
        "events": None if preview else events,
        "events_complete": not preview,
        "net_length": net,
        "indel_size": None if preview else sum(e["size"] for e in events),
        "indel_type": kind,
        "allele_sequence": reference[:start] + alt + reference[stop:],
        "alignment_view": {
            "reference": ref[offset : offset + 96],
            "allele": read[offset : offset + 96],
            "cut_index": cut_index - offset if cut_index is not None else -1,
        },
        "alignment_kind": "sequence_preview" if preview else "supported_allele",
        "raw_identity": matches / max(1, len(ref)),
        "identity": matches
        / max(1, sum(a != "-" and b != "-" for a, b in zip(ref, read))),
    }


def present(reference, cut, result, minimum):
    support = {}
    for row in result["details"]:
        if row["candidate"] is None:
            continue
        item = support.setdefault(row["candidate"], {"strands": Counter(), "names": []})
        item["strands"][row["strand"]] += 1
        if len(item["names"]) < 3:
            item["names"].append(row["name"])
    total = result["informative"]
    groups, outcomes = [], Counter(
        {"wt": 0, "in-frame": 0, "frameshift": 0, "unresolved": 0}
    )
    for allele in result["alleles"]:
        effect, count = allele["effect"], allele["reads"]
        display = allele_display(reference, cut, allele["key"], effect)
        reads = support[allele["id"]]
        group = {
            **display,
            "effect": effect,
            "read_count": count,
            "reads": count,
            "percentage": round(count * 100 / total, 1),
            "allele_percentage": round(count * 100 / total, 1),
            "sense_reads": reads["strands"]["sense"],
            "antisense_reads": reads["strands"]["antisense"],
            "example_reads": reads["names"],
            "frameshift_status": effect == "frameshift",
            "is_frameshift": effect == "frameshift",
            "seed_exact_reads": allele["seed_exact_reads"],
            "seed_indel_reads": allele.get("seed_indel_reads", allele["seed_exact_reads"]),
            "consensus_support_reads": allele.get("consensus_support_reads", 0),
        }
        groups.append(group)
        outcomes[effect] += count
    # Test the exact fraction, not a rounded displayed percentage.
    shown = [g for g in groups if meets_percent(g["read_count"], total, minimum)]
    unassigned = sum(result["unassigned"].values())
    outcomes["unassigned"] = unassigned
    screening = [g for g in groups if g["read_count"] * 100 >= 5 * total]
    uncertain = result["rejected"].get("uncertain_mapping", 0)
    resource = result["rejected"].get("resource", 0)
    no_call = result["unassigned"].get("no_call_bases", 0)
    reasons = []
    # Target-like excluded reads can hide an entire allele. Unrelated off-target
    # reads are not added to allele frequencies or this target-evidence bound.
    if (uncertain + resource) and (uncertain + resource) * 100 >= 5 * (total + uncertain + resource):
        reasons.append("Uncertain target placement or resource exclusions could hide an allele at the 5% screening floor.")
    if result["parameters"].get("candidates_omitted", 0):
        reasons.append("Allele discovery reached its candidate limit; the supported allele set may be incomplete.")
    if no_call and no_call * 100 >= 5 * total:
        reasons.append("Target sequences with N no-call bases could hide a major allele; these reads remain unassigned.")
    exact_minimum = result["parameters"].get("seed_minimum", 1)
    if any(a['reads'] * 100 >= 5 * total
           and a['seed_exact_reads'] < exact_minimum
           and max(a.get('seed_indel_reads', 0), a.get('consensus_support_reads', 0)) * 100 < 5 * total
           for a in result['alleles']):
        reasons.append("An allele at the screening threshold lacks sufficient independent seed support; additional assignments alone cannot establish it.")
    confidence = {"requires_review": bool(reasons), "reasons": reasons,
                  "no_call_reads": no_call,
                  "uncertain_mapping_reads": uncertain, "resource_excluded_reads": resource}
    return {
        "groups": shown,
        "screening_alleles": screening,
        "screening": screening_result(groups, total, unassigned, requires_review=bool(reasons)),
        "analysis_confidence": confidence,
        "outcome_counts": dict(outcomes),
        "frameshift_reads": outcomes["frameshift"],
        "displayed_reads": sum(g["read_count"] for g in shown),
        "hidden_reads": sum(g["read_count"] for g in groups if g not in shown),
        "unassigned_reads": unassigned,
        "unresolved_reads": outcomes["unresolved"],
        "evidence": [{**g, "read": g["example_reads"][0]} for g in groups[:12]],
    }
