"""Fixed-camera 2D drawing of the oil-spill world (used for both 'human' and 'rgb_array' modes).

Legend: blue sea, green-ish protected coast, sand islands (faded outline = not yet seen by the fleet),
black dots = free oil, brown = captured, red = beached on the coast, orange thick lines = intact boom,
red thin lines = broken boom link, crosses = the slot each vessel is heading for, faint circles = sensors.
"""
import numpy as np
import pygame

from .oil import BEACHED, CAPTURED, FREE

SEA = (214, 232, 246)
LAND = (176, 196, 132)
ISLAND = (205, 185, 130)
VIEW = 1.1   # half-width of the visible area in world units


def _px(screen, p):
    w, h = screen.get_size()
    return (int((p[0] + VIEW) / (2 * VIEW) * w), int((1 - (p[1] + VIEW) / (2 * VIEW)) * h))


def _scale(screen, r):
    return max(1, int(r / (2 * VIEW) * screen.get_size()[0]))


def _text(font, screen, xy, s, color=(20, 20, 20), size=14):
    font.render_to(screen, xy, s, color, size=size)


def draw_scene(screen, scenario, world, font):
    cfg = scenario.cfg
    screen.fill(SEA)
    w, h = screen.get_size()

    # protected coastline
    side, line = cfg["coast"]["side"], cfg["coast"]["line"]
    corners = {"south": [(-VIEW, -VIEW), (VIEW, -VIEW), (VIEW, line), (-VIEW, line)],
               "north": [(-VIEW, VIEW), (VIEW, VIEW), (VIEW, line), (-VIEW, line)],
               "west": [(-VIEW, -VIEW), (line, -VIEW), (line, VIEW), (-VIEW, VIEW)],
               "east": [(VIEW, -VIEW), (line, -VIEW), (line, VIEW), (VIEW, VIEW)]}[side]
    pygame.draw.polygon(screen, LAND, [_px(screen, c) for c in corners])
    lab = {"south": (0, line - 0.08), "north": (0, line + 0.05), "west": (line - 0.25, 0), "east": (line + 0.02, 0)}[side]
    _text(font, screen, _px(screen, (lab[0] - 0.2 if side in ("south", "north") else lab[0], lab[1])),
          "PROTECTED COAST" if side in ("south", "north") else "COAST", (60, 80, 30), 13)

    # islands: solid if the fleet has seen them, faded outline otherwise (shown for the viewer only)
    seen = scenario.knowledge.seen_islands if scenario.knowledge is not None else set(range(len(cfg["islands"])))
    for k, (x, y, r) in enumerate(cfg["islands"]):
        if k in seen:
            pygame.draw.circle(screen, ISLAND, _px(screen, (x, y)), _scale(screen, r))
            pygame.draw.circle(screen, (120, 100, 60), _px(screen, (x, y)), _scale(screen, r), 2)
        else:
            pygame.draw.circle(screen, (180, 190, 200), _px(screen, (x, y)), _scale(screen, r), 1)

    # reported spill location
    rep = cfg.get("reported_spill")
    if rep is not None:
        pygame.draw.circle(screen, (150, 60, 160), _px(screen, rep), _scale(screen, cfg["report_noise"] * 1.5), 1)

    # sensors
    for a in world.agents:
        if not a.disabled:
            pygame.draw.circle(screen, (185, 205, 225), _px(screen, a.state.p_pos), _scale(screen, cfg["sensor_radius"]), 1)

    # oil
    oil = scenario.oil
    for state, col in ((FREE, (15, 15, 15)), (CAPTURED, (140, 80, 20)), (BEACHED, (210, 30, 30))):
        for p in oil.pos[oil.state == state]:
            pygame.draw.circle(screen, col, _px(screen, p), 2)

    # boom
    intact = set(scenario.intact_pairs(world))
    for i, j in scenario.boom_chain(world):
        a, b = _px(screen, world.agents[i].state.p_pos), _px(screen, world.agents[j].state.p_pos)
        if (i, j) in intact:
            pygame.draw.line(screen, (255, 140, 0), a, b, 5)
        else:
            pygame.draw.line(screen, (220, 60, 60), a, b, 1)

    # target slots
    slots = scenario.overlay.get("slots", {})
    for a in world.agents:
        s = slots.get(a.name)
        if s is None or a.disabled:
            continue
        col = tuple(int(c * 255) for c in a.base_color)
        sp = _px(screen, s)
        pygame.draw.line(screen, col, (sp[0] - 5, sp[1] - 5), (sp[0] + 5, sp[1] + 5), 2)
        pygame.draw.line(screen, col, (sp[0] - 5, sp[1] + 5), (sp[0] + 5, sp[1] - 5), 2)

    # vessels
    for i, a in enumerate(world.agents):
        p = _px(screen, a.state.p_pos)
        r = _scale(screen, a.size)
        pygame.draw.circle(screen, tuple(int(c * 255) for c in a.color), p, r)
        pygame.draw.circle(screen, (0, 0, 0), p, r, 1)
        if a.disabled:
            pygame.draw.line(screen, (200, 0, 0), (p[0] - r, p[1] - r), (p[0] + r, p[1] + r), 2)
            pygame.draw.line(screen, (200, 0, 0), (p[0] - r, p[1] + r), (p[0] + r, p[1] - r), 2)
        _text(font, screen, (p[0] + r + 2, p[1] - r - 2), str(i), (0, 0, 0), 13)

    # current arrow
    c = np.array(cfg["current"])
    c = c / (np.linalg.norm(c) + 1e-12)
    o = np.array([-0.95, 0.95])
    pygame.draw.line(screen, (40, 90, 160), _px(screen, o), _px(screen, o + 0.15 * c), 3)
    pygame.draw.circle(screen, (40, 90, 160), _px(screen, o + 0.15 * c), 4)
    _text(font, screen, (_px(screen, o)[0] + 20, _px(screen, o)[1] - 6), "current", (40, 90, 160), 12)

    # HUD
    cnt = oil.counts()
    hud = ["t=%d  contained %.0f%%  beached %.0f%%  free %d" % (
        scenario.t, 100 * cnt["captured"] / oil.n, 100 * cnt["beached"] / oil.n, cnt["free"])]
    hud += scenario.overlay.get("hud", [])
    hud += ["EVENT t=%d: %s" % e for e in scenario.events[-2:]]
    for k, s in enumerate(hud):
        _text(font, screen, (150, 8 + 18 * k), s, (10, 10, 10), 14)
