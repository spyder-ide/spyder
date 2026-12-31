# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""General editor panel utilities."""

# Third-party imports
from intervaltree import IntervalTree


# ---- For the code folding panel
# -----------------------------------------------------------------------------
FOLDING_SIMILARITY = 0.80
"""
Hamming similarity from which a new folding region takes the status of an old
one.
"""


def is_similar_text(first, second):
    """
    Check if the Hamming similarity of two texts reaches FOLDING_SIMILARITY.

    Equal texts and texts whose lengths alone keep them below the threshold
    are answered without computing the distance, which takes time
    proportional to their length.
    """
    if first == second:
        return True

    # Every character past the end of the shorter text counts as different.
    longest = max(len(first), len(second))
    if 1 - abs(len(first) - len(second)) / longest < FOLDING_SIMILARITY:
        return False

    # Leave this import here to avoid importing Numpy (which is used by
    # textdistance) too early at startup.
    import textdistance

    similarity = textdistance.hamming.normalized_similarity(first, second)
    return similarity >= FOLDING_SIMILARITY


class FoldingRegion:
    """Internal representation of a code folding region."""

    def __init__(self, text, fold_range):
        self.text = text
        self.fold_range = fold_range
        self.children = []
        self.status = False

    def __repr__(self):
        return str(self)

    def __str__(self):
        return '({0}, {1}, {2})'.format(
            self.fold_range, self.text, self.status)


class FoldingStatus(dict):
    """
    Code folding status storage.

    This dictionary subclass is used to update and get the status of a
    folding region without having to deal with the internal representation.
    """

    def values(self):
        values = dict.values(self)
        return [x.status for x in values]

    def get(self, key):
        try:
            return self.__getitem__(key)
        except KeyError:
            return False

    def __getitem__(self, key):
        value = dict.__getitem__(self, key)
        return value.status

    def __setitem__(self, key, value):
        if isinstance(value, FoldingRegion):
            dict.__setitem__(self, key, value)
        else:
            region = dict.__getitem__(self, key)
            region.status = value


def copy_folding_status(current_regions, new_regions):
    """
    Copy the status of the current regions to the new ones similar to them.

    Both lists need to be sorted. Return True if each region has a similar one
    in the other list.
    """
    adding_folding = len(new_regions) > len(current_regions)
    current_iter = iter(current_regions)
    new_iter = iter(new_regions)
    current = next(current_iter, None)
    new = next(new_iter, None)
    all_similar = len(new_regions) == len(current_regions)

    while current is not None and new is not None:
        if is_similar_text(current.text, new.text):
            new.status = current.status
            current = next(current_iter, None)
            new = next(new_iter, None)
        else:
            all_similar = False
            if adding_folding:
                # New symbol added
                new = next(new_iter, None)
            else:
                # Symbol removed
                current = next(current_iter, None)

    return all_similar


def build_folding_tree(regions):
    """
    Add each region to the children of the innermost one that contains it.

    The regions need to be sorted. Return the root of the tree.
    """
    root = FoldingRegion(None, None)
    parents = [root]
    for region in regions:
        start, __ = region.fold_range
        while len(parents) > 1 and parents[-1].fold_range[1] <= start:
            parents.pop()
        parents[-1].children.append(region)
        parents.append(region)

    return root


def merge_folding(ranges, file_lines, eol, current_tree, root):
    """
    Get the folding tree for some ranges with the status of the current one.
    """
    new_ranges = sorted(
        (folding_range.start_line + 1, folding_range.end_line + 1)
        for folding_range in ranges
        if folding_range.end_line > folding_range.start_line
    )
    new_regions = [
        FoldingRegion(eol.join(file_lines[start - 1:end]), (start, end))
        for start, end in new_ranges
    ]
    current_regions = sorted(
        (interval.data for interval in current_tree),
        key=lambda region: region.fold_range
    )

    all_similar = copy_folding_status(current_regions, new_regions)
    if (
        all_similar
        and new_ranges == [region.fold_range for region in current_regions]
    ):
        for current, new in zip(current_regions, new_regions):
            current.text = new.text
        return current_tree, root

    tree = IntervalTree.from_tuples(
        (*region.fold_range, region) for region in new_regions
    )
    return tree, build_folding_tree(new_regions)


def collect_folding_regions(root):
    stack = [(x, 0, -1) for x in reversed(root.children)]
    folding_status = FoldingStatus({})
    folding_regions = {}
    folding_nesting = {}
    folding_levels = {}
    while stack:
        node, folding_level, folding_nest = stack.pop()
        start, end = node.fold_range
        folding_regions[start] = end
        folding_levels[start] = folding_level
        folding_nesting[start] = folding_nest
        folding_status[start] = node
        stack.extend(
            (x, folding_level + 1, start) for x in reversed(node.children)
        )
    return folding_regions, folding_nesting, folding_levels, folding_status
