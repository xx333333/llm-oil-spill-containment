"""Formation primitive library (after real spill-response boom configurations).

Every primitive maps (n, center, heading, spacing) to an ORDERED list of n slots; the boom runs between
consecutive slots (and closes the loop for ENCIRCLE).  Consecutive slots are `spacing` apart.

heading_deg: direction the formation FACES, i.e. towards where the oil comes from (usually against the
current).  For COLUMN it is the direction of travel.

  U_SWEEP       U-shaped catenary, mouth open towards `heading`: collects oil drifting into it.
  J_DEFLECT     straight boom angled `angle_deg` (default 40) off the flow, ending in a short hook:
                in strong current it keeps the oil's normal speed below the entrainment limit.
  ENCIRCLE      closed ring of radius set by spacing around `center`: traps a compact slick.
  LINE_ABREAST  straight line perpendicular to `heading`: search / barrier.
  COLUMN        single file along `heading` (leader at center): transit through narrow gaps.
  HOLD          stay where you are (slots = current positions).
"""
import numpy as np

PRIMITIVES = ("U_SWEEP", "J_DEFLECT", "ENCIRCLE", "LINE_ABREAST", "COLUMN", "HOLD")


def _unit(deg):
    a = np.deg2rad(deg)
    return np.array([np.cos(a), np.sin(a)])


def _rot(v, deg):
    a = np.deg2rad(deg)
    return np.array([v[0] * np.cos(a) - v[1] * np.sin(a), v[0] * np.sin(a) + v[1] * np.cos(a)])


def formation_slots(primitive, n, center, heading_deg, spacing, positions=None, angle_deg=40.0):
    """Return (slots array (n, 2), closed_boom bool)."""
    c = np.asarray(center, float)
    h = _unit(heading_deg)
    perp = np.array([-h[1], h[0]])
    k = np.arange(n) - (n - 1) / 2.0
    s = float(spacing)
    if n == 0:
        return np.zeros((0, 2)), False
    if primitive == "HOLD":
        return np.asarray(positions, float).copy(), False
    if n == 1 or primitive == "LINE_ABREAST":
        return c + np.outer(k * s, perp), False
    if primitive == "COLUMN":
        return c - np.outer(np.arange(n) * s, h), False
    if primitive == "U_SWEEP":
        half = np.deg2rad(80.0)                       # arc spans +-80 deg around the back of the U
        dphi = 2 * half / (n - 1)
        R = s / (2 * np.sin(dphi / 2))
        back = np.arctan2(-h[1], -h[0])
        phis = back + np.linspace(-half, half, n)
        # shift so that the arc's mid-depth sits at `center`
        pts = np.stack([np.cos(phis), np.sin(phis)], 1) * R
        pts = pts - pts.mean(axis=0)
        return c + pts, False
    if primitive == "ENCIRCLE":
        R = s / (2 * np.sin(np.pi / n)) if n >= 3 else s / 2
        phis = np.arctan2(h[1], h[0]) + np.linspace(0, 2 * np.pi, n, endpoint=False)
        return c + np.stack([np.cos(phis), np.sin(phis)], 1) * R, n >= 3
    if primitive == "J_DEFLECT":
        # boom line at angle_deg from the flow direction (flow = -h); last segment hooks upstream
        d = _rot(-h, angle_deg)
        m = n - 1 if n >= 3 else n
        body = c + np.outer((np.arange(m) - (m - 1) / 2.0) * s, d)
        if m == n:
            return body, False
        # body[-1] is the downstream end (d has a positive component along the flow); the hook bends
        # from there back towards the oncoming oil, cupping what slides along the boom
        cands = [_rot(d, 100.0), _rot(d, -100.0)]
        hook_dir = max(cands, key=lambda v: v @ h)
        return np.vstack([body, body[-1] + hook_dir * s]), False
    raise ValueError("unknown primitive %r" % primitive)
