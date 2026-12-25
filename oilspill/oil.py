"""Oil slick: a cloud of particles that drift with the current, spread, slide around islands,
beach on the protected coastline, or get captured by an intact boom segment.

Boom model: a particle that crosses an intact segment between two consecutive vessels is captured
(contained) if its speed normal to the boom, relative to the boom, is below `entrain_speed`;
otherwise it is entrained under the boom and passes (the main real-world failure mode of booms).
Captured oil is assumed recovered by skimmers and is frozen in place.
"""
import numpy as np

from .config import coast_land_mask

FREE, CAPTURED, BEACHED, ESCAPED = 0, 1, 2, 3


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


class OilSlick:
    def __init__(self, cfg, rng):
        s = cfg["slick"]
        self.cfg = cfg
        self.rng = rng
        self.n = int(s["n"])
        self.pos = np.array(s["center"]) + rng.normal(0, s["sigma"], (self.n, 2))
        self.state = np.zeros(self.n, dtype=int)
        cur = np.array(cfg["current"], float)
        speed = np.linalg.norm(cur) + 1e-12
        along, perp = cur / speed, np.array([-cur[1], cur[0]]) / speed
        k = s["drift_spread"]
        # each particle drifts with a slightly different velocity: the slick stretches over time
        self.drift = (cur * rng.uniform(1 - k, 1 + k, (self.n, 1))
                      + perp * speed * rng.uniform(-k, k, (self.n, 1)))
        self.diffusion = s["diffusion"]
        self.entrained_events = 0
        self.captured_step = np.full(self.n, -1)

    def counts(self):
        return {name: int((self.state == v).sum()) for name, v in
                (("free", FREE), ("captured", CAPTURED), ("beached", BEACHED), ("escaped", ESCAPED))}

    def step(self, t, seg_prev, seg_now, islands):
        """seg_prev / seg_now: arrays (k, 2, 2) of intact boom segments before and after this step
        (same segments, so relative motion is known).  islands: list of (x, y, r)."""
        free = self.state == FREE
        if not free.any():
            return
        idx = np.flatnonzero(free)
        old = self.pos[idx].copy()
        new = old + self.drift[idx] + self.rng.normal(0, self.diffusion, (len(idx), 2))

        # oil slides around islands rather than entering them
        for x, y, r in islands:
            d = new - (x, y)
            dist = np.linalg.norm(d, axis=1)
            inside = dist < r
            if inside.any():
                nrm = d[inside] / dist[inside, None].clip(1e-9)
                tan = np.stack([-nrm[:, 1], nrm[:, 0]], axis=1)
                dr = self.drift[idx[inside]]
                along = (dr * tan).sum(axis=1)
                sgn = np.where(np.abs(along) > 1e-9, np.sign(along), self.rng.choice([-1, 1], inside.sum()))
                slide = np.maximum(np.abs(along), 0.6 * np.linalg.norm(dr, axis=1))
                new[inside] = np.array((x, y)) + nrm * r * 1.001 + tan * (sgn * slide)[:, None]

        # boom capture
        captured = np.zeros(len(idx), bool)
        for (a0, b0), (a1, b1) in zip(seg_prev, seg_now):
            e0, e1 = b0 - a0, b1 - a1
            l0, l1 = np.linalg.norm(e0), np.linalg.norm(e1)
            if l0 < 1e-6 or l1 < 1e-6:
                continue
            s0 = _cross(e0, old - a0) / l0
            s1 = _cross(e1, new - a1) / l1
            tt = ((new - a1) @ e1) / (l1 * l1)
            crossed = ((s0 > 0) != (s1 > 0)) & (tt >= 0) & (tt <= 1) & (np.abs(s0) < 0.15) & ~captured
            if not crossed.any():
                continue
            # entrainment depends on the oil's drift relative to the (moving) boom, normal to the boom
            nrm = np.array([-e1[1], e1[0]]) / l1
            v_boom = ((a1 - a0) + (b1 - b0)) / 2.0
            rel_normal = np.abs((self.drift[idx] - v_boom) @ nrm)
            slow = rel_normal <= self.cfg["entrain_speed"]
            captured |= crossed & slow
            self.entrained_events += int((crossed & ~slow).sum())
        cap_idx = idx[captured]
        self.state[cap_idx] = CAPTURED
        self.captured_step[cap_idx] = t
        # captured particles stay where they met the boom
        moving = ~captured
        self.pos[idx[moving]] = new[moving]

        mv = idx[moving]
        beached = coast_land_mask(self.cfg, self.pos[mv])
        self.state[mv[beached]] = BEACHED
        h = self.cfg["world_half"] + 0.05
        out = (np.abs(self.pos[mv]) > h).any(axis=1) & ~beached
        self.state[mv[out]] = ESCAPED
