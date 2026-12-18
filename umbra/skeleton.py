"""Stick-figure definitions shared by the vision, replay and dashboard code.

We keep 13 of MediaPipe's 33 body points. Faces are reduced to a single
nose point, so nothing that identifies a person is ever kept.
"""

from __future__ import annotations

import math

# MediaPipe landmark indices we keep, in our own order 0..12
MP_KEEP = [0, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28]
NAMES = [
    "nose", "l_shoulder", "r_shoulder", "l_elbow", "r_elbow", "l_wrist", "r_wrist",
    "l_hip", "r_hip", "l_knee", "r_knee", "l_ankle", "r_ankle",
]
NOSE, LSH, RSH, LEL, REL, LWR, RWR, LHIP, RHIP, LKN, RKN, LAN, RAN = range(13)
EDGES = [
    (LSH, RSH), (LSH, LEL), (LEL, LWR), (RSH, REL), (REL, RWR),
    (LSH, LHIP), (RSH, RHIP), (LHIP, RHIP),
    (LHIP, LKN), (LKN, LAN), (RHIP, RKN), (RKN, RAN),
]


def mid(a, b):
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def hip_center(kp):
    return mid(kp[LHIP], kp[RHIP])


def shoulder_center(kp):
    return mid(kp[LSH], kp[RSH])


def torso_len(kp):
    t = dist(shoulder_center(kp), hip_center(kp))
    return t if t > 1e-3 else 0.15


def scaled(kp, aspect):
    """Convert normalised (0..1) points so x and y use the same unit."""
    return [(x * aspect, y) for x, y in kp]
