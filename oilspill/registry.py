"""Named controller configurations used by the CLI and the experiment runner."""
from .controllers.handcoded import HandCodedController
from .controllers.method import MethodController, RepairOnlyController
from .controllers.naive_llm import NaiveLLMController

CONTROLLERS = {
    "handcoded": lambda: HandCodedController(),
    "naive_llm": lambda: NaiveLLMController(),
    "method": lambda: MethodController(name="method"),
    # ablations of the method: one component removed at a time
    "abl_fixed_interval": lambda: MethodController(name="abl_fixed_interval", event_triggered=False),
    "abl_flat_text": lambda: MethodController(name="abl_flat_text", scene_graph=False),
    "abl_raw_waypoints": lambda: MethodController(name="abl_raw_waypoints", primitives=False),
    "abl_no_verifier": lambda: MethodController(name="abl_no_verifier", verifier=False),
    # control: method pipeline with a fixed, uninformed answer instead of the LLM (verifier does all the work)
    "repair_only": lambda: RepairOnlyController(),
}
MAIN = ["handcoded", "naive_llm", "method"]
ABLATIONS = ["method", "abl_fixed_interval", "abl_flat_text", "abl_raw_waypoints", "abl_no_verifier", "repair_only"]


def make(name):
    return CONTROLLERS[name]()
