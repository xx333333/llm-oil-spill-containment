"""Verifier: checks LLM output against what the fleet KNOWS before anything is executed.

Rejects output that cannot be interpreted (unknown primitive, non-numeric centre/heading); repairs the rest:
  - spacing outside [MIN_SPACING, 0.9 * boom_max]  -> clipped (otherwise links break or vessels collide)
  - vessel order with unknown / broken-down / duplicate vessels -> cleaned, missing active vessels appended
  - centre outside the operating area or on land -> moved into open water
  - slots inside (or boom links crossing) KNOWN islands -> the whole formation is shifted to the nearest
    conflict-free placement; if none is found, individual slots are pushed out of the islands
  - slots on land / off the map -> moved back
  - boom order reversed if that clearly shortens the deployment (no crossing paths)
Each repair is reported as a short string so it can be logged and counted.
"""
import numpy as np

from .config import coast_distance, coast_normal
from .controllers.base import Plan, best_order, index_of
from .primitives import PRIMITIVES, formation_slots

MIN_SPACING = 0.18
ISLAND_MARGIN = 0.07
EDGE = 0.06


def _seg_circle(p, q, c, r):
    seg = q - p
    t = np.clip(np.dot(c - p, seg) / (seg @ seg + 1e-12), 0, 1)
    return np.linalg.norm(p + t * seg - c) < r


def _conflicts(slots, islands, coast_cfg, half, closed):
    bad = 0
    for x, y, r in islands:
        c = np.array([x, y])
        bad += int((np.linalg.norm(slots - c, axis=1) < r + ISLAND_MARGIN).sum())
        n = len(slots)
        pairs = list(zip(range(n - 1), range(1, n))) + ([(n - 1, 0)] if closed and n >= 3 else [])
        bad += sum(_seg_circle(slots[i], slots[j], c, r + 0.02) for i, j in pairs)
    bad += int((coast_distance(coast_cfg, slots) < EDGE).sum())
    bad += int((np.abs(slots) > half - EDGE).any(axis=1).sum())
    return bad


def _fix_point(p, islands, coast_cfg, half):
    p = np.array(p, float)
    for x, y, r in islands:
        d = p - (x, y)
        dist = np.linalg.norm(d)
        if dist < r + ISLAND_MARGIN:
            p = np.array([x, y]) + (d / dist if dist > 1e-9 else np.array([1.0, 0])) * (r + ISLAND_MARGIN + 0.01)
    p = np.clip(p, -half + EDGE, half - EDGE)
    dc = coast_distance(coast_cfg, p)[0]
    if dc < EDGE:
        p = p - coast_normal(coast_cfg) * (EDGE - dc)
    return p


def clean_order(order, snap, repairs):
    active = [n for n, v in snap["vessels"].items() if v["active"]]
    out = []
    for n in order or []:
        n = str(n).strip()
        if n.isdigit():
            n = "vessel_" + n
        if n not in snap["vessels"]:
            repairs.append("dropped unknown vessel %r from order" % n)
        elif not snap["vessels"][n]["active"]:
            repairs.append("dropped broken-down %s from order" % n)
        elif n in out:
            repairs.append("removed duplicate assignment of %s" % n)
        else:
            out.append(n)
    for n in active:
        if n not in out:
            repairs.append("appended unassigned active %s" % n)
            out.append(n)
    return out


def verify_formation(cmd, snap, cfg_view):
    """cmd: dict with primitive, center, heading_deg, spacing, vessel_order[, deflect_angle_deg].
    Returns (Plan or None, repairs list, reject reason or None)."""
    repairs = []
    prim = str(cmd.get("primitive", "")).strip().upper().replace(" ", "_").replace("-", "_")
    if prim not in PRIMITIVES:
        return None, repairs, "unknown primitive %r" % cmd.get("primitive")
    try:
        center = np.array([float(v) for v in cmd.get("center")][:2])
        heading = float(cmd.get("heading_deg"))
        spacing = float(cmd.get("spacing"))
        angle = float(cmd.get("deflect_angle_deg") or 40.0)
    except (TypeError, ValueError):
        return None, repairs, "non-numeric parameters"
    if len(center) != 2 or not np.all(np.isfinite(center)) or not np.isfinite(heading) or not np.isfinite(spacing):
        return None, repairs, "non-finite parameters"
    hi = 0.9 * snap["boom_max"]
    if not MIN_SPACING <= spacing <= hi:
        repairs.append("spacing %.2f clipped to [%.2f, %.2f]" % (spacing, MIN_SPACING, hi))
        spacing = float(np.clip(spacing, MIN_SPACING, hi))
    if not 10 <= angle <= 80:
        repairs.append("deflect angle %.0f clipped" % angle)
        angle = float(np.clip(angle, 10, 80))
    islands = [(i["center"][0], i["center"][1], i["radius"]) for i in snap["islands"]]
    coast_cfg = {"coast": snap["coast"]}
    half = snap["world_half"]
    c2 = _fix_point(center, [], coast_cfg, half)
    if np.linalg.norm(c2 - center) > 1e-6:
        repairs.append("centre moved off land / into the operating area")
        center = c2
    order = clean_order(cmd.get("vessel_order"), snap, repairs)
    pos = {n: snap["vessels"][n]["pos"] for n in order}
    if prim == "HOLD":
        slots, closed = formation_slots("HOLD", len(order), center, heading, spacing, positions=[pos[n] for n in order])
        return _plan(prim, order, slots, closed, center, heading, spacing), repairs, None

    slots, closed = formation_slots(prim, len(order), center, heading, spacing, angle_deg=angle)
    if _conflicts(slots, islands, coast_cfg, half, closed):
        best = None
        h = np.deg2rad(heading)
        ax = [np.array([np.cos(h), np.sin(h)]), np.array([-np.sin(h), np.cos(h)])]
        for rad in np.arange(0.05, 0.5, 0.05):
            for ang in np.linspace(0, 2 * np.pi, 16, endpoint=False):
                off = rad * (np.cos(ang) * ax[0] + np.sin(ang) * ax[1])
                cand, _ = formation_slots(prim, len(order), center + off, heading, spacing, angle_deg=angle)
                if not _conflicts(cand, islands, coast_cfg, half, closed):
                    best = (center + off, cand)
                    break
            if best:
                break
        if best:
            repairs.append("formation shifted by %.2f to clear known islands/coast" % np.linalg.norm(best[0] - center))
            center, slots = best
        else:
            slots = np.array([_fix_point(s, islands, coast_cfg, half) for s in slots])
            repairs.append("slots pushed out of islands individually (no clear placement found)")
    new_order = best_order(order, slots, pos)
    return _plan(prim, new_order, slots, closed, center, heading, spacing), repairs, None


def verify_waypoints(wps, order, snap):
    """For the no-primitive ablation: raw waypoints per vessel + boom order."""
    repairs = []
    order = clean_order(order, snap, repairs)
    islands = [(i["center"][0], i["center"][1], i["radius"]) for i in snap["islands"]]
    coast_cfg = {"coast": snap["coast"]}
    out = {}
    for n in order:
        v = (wps or {}).get(n)
        try:
            p = np.array([float(v[0]), float(v[1])])
            assert np.all(np.isfinite(p))
        except Exception:
            repairs.append("missing/invalid waypoint for %s: hold position" % n)
            p = np.array(snap["vessels"][n]["pos"], float)
        q = _fix_point(p, islands, coast_cfg, snap["world_half"])
        if np.linalg.norm(q - p) > 1e-6:
            repairs.append("waypoint of %s moved out of island/land" % n)
        out[n] = q
    names = list(out)
    for a in range(len(names)):
        for b in range(a + 1, len(names)):
            d = out[names[b]] - out[names[a]]
            if np.linalg.norm(d) < MIN_SPACING * 0.8:
                repairs.append("waypoints of %s and %s too close: separated" % (names[a], names[b]))
                u = d / np.linalg.norm(d) if np.linalg.norm(d) > 1e-6 else np.array([1.0, 0])
                out[names[b]] = out[names[a]] + u * MIN_SPACING
    plan = Plan(slots={n: tuple(p) for n, p in out.items()}, order=[index_of(n) for n in order], closed=False,
                label="raw waypoints (verified)", primitive="RAW")
    return plan, repairs


# ---------------------------------------------------------------------- relevance check
RELEVANCE_RADIUS = 0.35      # a formation centre farther than this from the oil's predicted path is irrelevant
PATH_AHEAD = (30, 150)       # predicted path segment (steps ahead) where an intercept makes sense


def predicted_path(snap):
    """Segment (p0, p1) along which the oil is expected to drift, from observed information only:
    the last slick estimate if oil has been seen, otherwise the noisy initial report drifting with the current."""
    oil = snap["oil"]
    if oil is not None:
        start = np.array(oil["centroid"]) + np.array(oil["drift_per_step"]) * oil["age_steps"]
        drift = np.array(oil["drift_per_step"])
    else:
        start = np.array(snap["reported_spill"]) + np.array(snap["current_per_step"]) * snap["step"]
        drift = np.array(snap["current_per_step"])
    p0, p1 = start + drift * PATH_AHEAD[0], start + drift * PATH_AHEAD[1]
    # clip the path so it never extends onto land
    coast_cfg = {"coast": snap["coast"]}
    if coast_distance(coast_cfg, p1)[0] < EDGE:
        d0, d1 = coast_distance(coast_cfg, p0)[0], coast_distance(coast_cfg, p1)[0]
        t = np.clip((d0 - 2 * EDGE) / (d0 - d1 + 1e-12), 0, 1)
        p1 = p0 + t * (p1 - p0)
    return p0, p1, start


def nearest_on_path(point, snap):
    p0, p1, _ = predicted_path(snap)
    seg = p1 - p0
    t = np.clip(np.dot(np.asarray(point) - p0, seg) / (seg @ seg + 1e-12), 0, 1)
    return p0 + t * seg


def relevance_problem(center, snap):
    """None if the formation centre is close to the oil's predicted path (or the reported spill); otherwise a
    reason string suitable for feeding back to the LLM."""
    center = np.asarray(center, float)
    q = nearest_on_path(center, snap)
    d_path = float(np.linalg.norm(center - q))
    d_report = float(np.linalg.norm(center - np.array(snap["reported_spill"]))) if snap["oil"] is None else np.inf
    if min(d_path, d_report) <= RELEVANCE_RADIUS:
        return None
    src = "observed slick" if snap["oil"] is not None else "reported spill"
    return ("formation centre (%.2f, %.2f) is %.2f away from the %s's predicted drift path (nearest point on it: "
            "(%.2f, %.2f)); the boom would never meet the oil. Place the centre on or within %.2f of that path."
            % (center[0], center[1], d_path, src, q[0], q[1], RELEVANCE_RADIUS))


def _plan(prim, order, slots, closed, center, heading, spacing):
    return Plan(slots={n: tuple(s) for n, s in zip(order, slots)}, order=[index_of(n) for n in order],
                closed=closed, label="%s c=(%.2f,%.2f) hdg=%.0f sp=%.2f" % (prim, center[0], center[1], heading, spacing),
                primitive=prim)
