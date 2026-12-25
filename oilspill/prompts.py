"""How the world is described to the LLM.  Everything here is built from a FleetKnowledge snapshot only
(observed information), never from the simulator's ground truth.

  mission_text(snap)       shared task description (same for every LLM controller)
  flat_text(snap, extra)   plain-text state; extra=True adds the same derived quantities the scene graph has
  scene_graph(snap, ...)   JSON scene graph: nodes (vessels, islands, slick, coast, report) + relations
"""
import json

import numpy as np

from .config import coast_distance


def _r(x, n=3):
    return [round(float(v), n) for v in x] if hasattr(x, "__len__") else round(float(x), n)


def coast_desc(snap):
    c = snap["coast"]
    axis = "y" if c["side"] in ("south", "north") else "x"
    op = "<" if c["side"] in ("south", "west") else ">"
    return "protected coastline on the %s side: land is where %s %s %.2f" % (c["side"], axis, op, c["line"])


def mission_text(snap):
    n = len(snap["vessels"])
    return (
        "You command %d oil-spill response vessels (vessel_0 ... vessel_%d) in a 2D sea area spanning -1..1 on "
        "both axes. An oil slick is drifting with the current towards the %s. Goal: contain as much oil as "
        "possible before it reaches the coast, without any collisions between vessels or with islands.\n"
        "Rules of the world:\n"
        "- A containment boom is towed between consecutive ACTIVE vessels in boom order. A boom link only exists "
        "while its two vessels are at most %.2f apart; farther apart, that link is broken and oil passes.\n"
        "- Oil that drifts into an intact boom link is captured, unless it crosses the boom faster than %.4f "
        "units/step relative to the boom (then it slips under). So hold the boom still or move it slowly, "
        "and angle it to the flow when the current is strong.\n"
        "- Islands block vessels and oil (oil slides around them). Vessels only see oil and islands within %.2f "
        "of themselves; unseen islands may exist.\n"
        "- Vessels move at most 0.04 units/step; the oil drifts with the current (given per step).\n"
        "- A vessel may break down at any time; broken-down vessels stop and drop out of the boom.\n"
        "- Oil was reported near %s (uncertainty about +-%.2f)."
        % (n, n - 1, coast_desc(snap), snap["boom_max"], snap.get("entrain_speed", 0.006), snap["sensor_radius"],
           _r(snap["reported_spill"], 2), snap["report_uncertainty"]))


def predicted_centroid(snap, k):
    oil = snap["oil"]
    if oil is None:
        return None
    d = np.array(oil["drift_per_step"])
    return np.array(oil["centroid"]) + d * (oil["age_steps"] + k)


def eta_to_coast(snap):
    oil = snap["oil"]
    if oil is None:
        return None
    d = np.array(oil["drift_per_step"])
    c = np.array(oil["centroid"]) + d * oil["age_steps"]
    dist = coast_distance({"coast": snap["coast"]}, c)[0]
    closing = -(coast_distance({"coast": snap["coast"]}, c + d)[0] - dist)
    return int(dist / closing) if closing > 1e-6 else None


def _seg_hits_circle(p, q, c, r):
    p, q, c = map(np.asarray, (p, q, c))
    seg = q - p
    t = np.clip(np.dot(c - p, seg) / (seg @ seg + 1e-12), 0, 1)
    return np.linalg.norm(p + t * seg - c) < r


def flat_text(snap, extra=False, plan=None):
    L = ["Step %d. Current (oil drift) %s units/step. %s." % (snap["step"], snap["current_per_step"], coast_desc(snap))]
    for n, v in snap["vessels"].items():
        L.append("%s at %s, velocity %s/step, %s." % (n, _r(v["pos"], 2), _r(v["vel_per_step"], 3),
                                                     "active" if v["active"] else "BROKEN DOWN"))
    if snap["islands"]:
        for isl in snap["islands"]:
            L.append("Known island %s: centre %s, radius %.2f." % (isl["id"], _r(isl["center"], 2), isl["radius"]))
    else:
        L.append("No islands seen yet.")
    oil = snap["oil"]
    if oil is None:
        L.append("No oil seen yet. Reported spill location %s." % _r(snap["reported_spill"], 2))
    else:
        L.append("Oil: %d particles visible now; slick centroid %s, radius %.2f, bounding box %s to %s, last seen at "
                 "step %d; estimated slick drift %s/step." % (oil["n_visible_now"], _r(oil["centroid"], 2), oil["radius"],
                                                             _r(oil["bbox"][0], 2), _r(oil["bbox"][1], 2),
                                                             oil["last_seen_step"], _r(oil["drift_per_step"], 4)))
    L.append("Oil captured by the boom so far: %d particles." % snap["oil_captured_particles"])
    if extra:
        if oil is not None:
            L.append("Predicted slick centroid: in 30 steps %s, in 60 steps %s, in 100 steps %s. Estimated steps until "
                     "the slick reaches the coast: %s." % (_r(predicted_centroid(snap, 30), 2), _r(predicted_centroid(snap, 60), 2),
                                                       _r(predicted_centroid(snap, 100), 2), eta_to_coast(snap)))
        if plan is not None:
            L.append("Current formation: %s; boom order %s." % (plan.label, ["vessel_%d" % i for i in plan.order]))
    return "\n".join(L)


def scene_graph(snap, plan=None, intact_links=None):
    """Scene graph as a JSON-able dict: typed nodes with attributes and (subject, relation, object, attrs) edges."""
    nodes, edges = [], []
    oil = snap["oil"]
    slots = plan.slots if plan else {}
    for n, v in snap["vessels"].items():
        node = {"id": n, "type": "vessel", "pos": _r(v["pos"], 2), "status": "active" if v["active"] else "broken_down"}
        if n in slots and v["active"]:
            node["slot"] = _r(slots[n], 2)
            node["dist_to_slot"] = round(float(np.linalg.norm(np.subtract(v["pos"], slots[n]))), 2)
        nodes.append(node)
    for isl in snap["islands"]:
        nodes.append({"id": isl["id"], "type": "island", "center": _r(isl["center"], 2), "radius": isl["radius"]})
    nodes.append({"id": "coast", "type": "protected_coastline", "desc": coast_desc(snap)})
    if oil is None:
        nodes.append({"id": "spill_report", "type": "reported_spill", "pos": _r(snap["reported_spill"], 2),
                      "uncertainty": snap["report_uncertainty"]})
    else:
        nodes.append({"id": "slick", "type": "oil_slick", "centroid": _r(oil["centroid"], 2), "radius": oil["radius"],
                      "visible_particles": oil["n_visible_now"], "last_seen_step": oil["last_seen_step"],
                      "drift_per_step": _r(oil["drift_per_step"], 4),
                      "predicted_centroid": {"+30": _r(predicted_centroid(snap, 30), 2),
                                             "+60": _r(predicted_centroid(snap, 60), 2),
                                             "+100": _r(predicted_centroid(snap, 100), 2)},
                      "captured_so_far": snap["oil_captured_particles"]})
        eta = eta_to_coast(snap)
        edges.append(["slick", "threatens", "coast", {"eta_steps": eta}])
    target = predicted_centroid(snap, 0) if oil is not None else np.array(snap["reported_spill"])
    for isl in snap["islands"]:
        c, r = np.array(isl["center"]), isl["radius"]
        for n, v in snap["vessels"].items():
            if not v["active"]:
                continue
            gap = np.linalg.norm(np.subtract(v["pos"], c)) - r
            if gap < 0.2:
                edges.append([n, "near", isl["id"], {"gap": round(float(gap), 2)}])
            dest = slots.get(n, target)
            if _seg_hits_circle(v["pos"], dest, c, r + 0.05):
                edges.append([isl["id"], "blocks", n, {"route_to": "slot" if n in slots else "slick"}])
        if oil is not None and _seg_hits_circle(predicted_centroid(snap, 0), predicted_centroid(snap, 120), c, r + oil["radius"]):
            edges.append([isl["id"], "in_drift_path_of", "slick", {}])
        for n, s in slots.items():
            if np.linalg.norm(np.subtract(s, c)) < r + 0.05:
                edges.append([n + "_slot", "inside", isl["id"], {}])
    order = plan.order if plan else []
    for k, i in enumerate(order):
        edges.append(["vessel_%d" % i, "assigned_to", "boom_position_%d" % k, {}])
    for i, j in (intact_links or []):
        edges.append(["vessel_%d" % i, "boom_link_intact", "vessel_%d" % j, {}])
    g = {"step": snap["step"], "current_per_step": snap["current_per_step"], "nodes": nodes, "edges": edges}
    if plan is not None:
        g["formation"] = {"primitive": plan.primitive, "label": plan.label, "boom_order": ["vessel_%d" % i for i in order]}
    return g


def scene_graph_text(snap, plan=None, intact_links=None):
    return json.dumps(scene_graph(snap, plan, intact_links), separators=(",", ":"))
