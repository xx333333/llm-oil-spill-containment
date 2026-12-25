"""MPE2 scenario for oil-spill containment.

Vessels are MPE2 agents (point masses with collisions), islands are colliding MPE2 landmarks.  The oil
slick, the current, the boom and the scheduled breakdown are layered on top in `post_step`, which runs
right after every MPE2 world step.  The boom order (which vessel is towed to which) is set by whatever
controller is in charge, via `scenario.set_boom(order, closed)`.
"""
import numpy as np
from mpe2._mpe_utils.core import Agent, Landmark, World
from mpe2._mpe_utils.scenario import BaseScenario
from mpe2._mpe_utils.simple_env import SimpleEnv, make_env
from pettingzoo.utils.conversions import parallel_wrapper_fn

from .config import coast_distance, coast_normal
from .oil import OilSlick

VESSEL_COLORS = [(0.10, 0.35, 0.85), (0.85, 0.35, 0.10), (0.15, 0.65, 0.25), (0.65, 0.15, 0.65),
                 (0.10, 0.65, 0.70), (0.70, 0.60, 0.10)]


class SafeWorld(World):
    """MPE2 world whose contact force does not divide by zero when two bodies coincide."""

    def get_collision_force(self, entity_a, entity_b):
        if (not entity_a.collide) or (not entity_b.collide) or entity_a is entity_b:
            return [None, None]
        if not (entity_a.movable or entity_b.movable):
            return [None, None]
        delta_pos = entity_a.state.p_pos - entity_b.state.p_pos
        dist = np.sqrt(np.sum(np.square(delta_pos)))
        if dist < 1e-6:
            delta_pos, dist = np.array([1e-6, 0.0]), 1e-6
        dist_min = entity_a.size + entity_b.size
        k = self.contact_margin
        penetration = np.logaddexp(0, -(dist - dist_min) / k) * k
        force = self.contact_force * delta_pos / dist * penetration
        return [+force if entity_a.movable else None, -force if entity_b.movable else None]


class OilSpillScenario(BaseScenario):
    def __init__(self, cfg):
        self.cfg = cfg
        self.t = 0
        self.oil = None
        self.boom_order = list(range(cfg["n_vessels"]))
        self.boom_closed = False
        self.events = []           # (step, text) of scheduled environment events
        self.overlay = {}          # anything controllers want drawn (slots, labels, HUD text)
        self.knowledge = None      # set by the runner, used only for drawing what the fleet has seen

    # ---------------------------------------------------------------- world construction
    def make_world(self):
        world = SafeWorld()
        world.dim_c = 2
        cfg = self.cfg
        world.agents = []
        for i in range(cfg["n_vessels"]):
            a = Agent()
            a.name = "vessel_%d" % i
            a.size = cfg["vessel_size"]
            a.silent = True
            a.collide = True
            a.max_speed = cfg["max_speed"]
            a.accel = cfg["accel"]
            a.color = np.array(VESSEL_COLORS[i % len(VESSEL_COLORS)])
            a.base_color = a.color.copy()
            a.disabled = False
            world.agents.append(a)
        world.landmarks = []
        for k, (_, _, r) in enumerate(cfg["islands"]):
            lm = Landmark()
            lm.name = "island_%d" % k
            lm.size = r
            lm.collide = True
            lm.movable = False
            lm.color = np.array([0.76, 0.70, 0.50])
            world.landmarks.append(lm)
        return world

    def reset_world(self, world, np_random):
        cfg = self.cfg
        self.t = 0
        self.events = []
        self.boom_order = list(range(cfg["n_vessels"]))
        self.boom_closed = False
        for a, xy in zip(world.agents, cfg["staging"]):
            a.state.p_pos = np.array(xy, float)
            a.state.p_vel = np.zeros(world.dim_p)
            a.state.c = np.zeros(world.dim_c)
            a.disabled = False
            a.color = a.base_color.copy()
        for lm, (x, y, _) in zip(world.landmarks, cfg["islands"]):
            lm.state.p_pos = np.array([x, y], float)
            lm.state.p_vel = np.zeros(world.dim_p)
        self.oil = OilSlick(cfg, np.random.default_rng(cfg["seed"] + 1000))
        self.overlay = {}

    # ---------------------------------------------------------------- boom
    def set_boom(self, order, closed=False):
        self.boom_order = [int(i) for i in order]
        self.boom_closed = bool(closed)

    def boom_chain(self, world):
        """Consecutive pairs of *active* vessels in boom order (vessel indices)."""
        act = [i for i in self.boom_order if not world.agents[i].disabled]
        pairs = list(zip(act[:-1], act[1:]))
        if self.boom_closed and len(act) >= 3:
            pairs.append((act[-1], act[0]))
        return pairs

    def intact_pairs(self, world, positions=None):
        pos = positions if positions is not None else np.array([a.state.p_pos for a in world.agents])
        return [(i, j) for i, j in self.boom_chain(world)
                if np.linalg.norm(pos[i] - pos[j]) <= self.cfg["boom_max"]]

    # ---------------------------------------------------------------- dynamics added on top of MPE2
    def post_step(self, world, prev_pos):
        cfg = self.cfg
        cur = np.array(cfg["current"])
        h = cfg["world_half"] - cfg["vessel_size"]
        for a in world.agents:
            a.state.p_pos = a.state.p_pos + cur                    # vessels drift with the current too
            a.state.p_pos = np.clip(a.state.p_pos, -h, h)
            d = coast_distance(cfg, a.state.p_pos)[0]
            if d < cfg["vessel_size"]:                              # cannot sail onto the coast
                a.state.p_pos = a.state.p_pos + coast_normal(cfg) * (d - cfg["vessel_size"])
        now = np.array([a.state.p_pos for a in world.agents])
        pairs = self.intact_pairs(world, now)
        seg_prev = [(prev_pos[i], prev_pos[j]) for i, j in pairs]
        seg_now = [(now[i], now[j]) for i, j in pairs]
        self.oil.step(self.t, seg_prev, seg_now, cfg["islands"])

        self.t += 1
        bd = cfg.get("breakdown")
        if bd is not None and self.t == bd["step"]:
            a = world.agents[bd["vessel"]]
            a.disabled = True
            a.color = np.array([0.45, 0.45, 0.45])
            self.events.append((self.t, "%s broke down" % a.name))

    # ---------------------------------------------------------------- MPE2 hooks
    def is_terminal(self, world):
        return self.oil is not None and self.oil.counts()["free"] == 0

    def reward(self, agent, world):
        return 0.0

    def observation(self, agent, world):
        # MPE2 needs a fixed-size vector; controllers never use it (they read FleetKnowledge)
        return np.concatenate([agent.state.p_pos, agent.state.p_vel])


class OilSpillEnv(SimpleEnv):
    metadata = {"render_modes": ["human", "rgb_array"], "is_parallelizable": True, "render_fps": 20,
                "name": "oilspill_v0"}

    def __init__(self, cfg, render_mode=None):
        scenario = OilSpillScenario(cfg)
        super().__init__(scenario=scenario, world=scenario.make_world(), max_cycles=cfg["max_steps"],
                         render_mode=render_mode, continuous_actions=True, dynamic_rescaling=False)

    def _set_action(self, action, agent, action_space, time=None):
        super()._set_action(action, agent, action_space, time)
        if agent.disabled:
            agent.action.u = np.zeros(self.world.dim_p)

    def _execute_world_step(self):
        prev = np.array([a.state.p_pos.copy() for a in self.world.agents])
        super()._execute_world_step()
        self.scenario.post_step(self.world, prev)

    def draw(self):
        from .render import draw_scene
        draw_scene(self.screen, self.scenario, self.world, self.game_font)


env = make_env(OilSpillEnv)
parallel_env = parallel_wrapper_fn(env)
