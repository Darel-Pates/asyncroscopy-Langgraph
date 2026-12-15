from conftest import BenchScope
from test_nodes import Script, looped

from workflow_server.graph import run
from workflow_server.learn_from_corrections import Corrections
from workflow_server.roles import ScopeError


def test_a_corrected_call_is_a_lesson_and_the_same_inputs_are_not():
    seen = Corrections()
    assert seen.worked("set_optics_focus", {"defocus_m": 1e-7}) is None
    seen.refused_call("set_optics_focus", {"defocus_m": 500}, "defocus_m must be at most 3e-05")
    problem, fix = seen.worked("set_optics_focus", '{"defocus_m": 5e-7}')
    assert "500" in problem and "at most" in problem and "5e-07" in fix and "\\" not in problem + fix
    seen.refused_call("t", '{"a": 1}', "too far")
    assert seen.worked("t", '{"a":1}') is None  # the same inputs written as text with other spacing
    seen.refused_call("t", "{}", "too far")
    assert seen.worked("t", {}) is None


def test_an_agent_that_fixes_its_own_units_leaves_one_lesson_however_often(library, scope):
    workflow = looped(library)
    for _ in range(3):
        script = Script([("set_optics_focus", '{"defocus_m": 500.0}')], [("set_optics_focus", {"defocus_m": 5e-7})], [("answer", {"good_enough": True})])
        assert run(workflow, scope, model=script)["status"] == "done"
    (lesson,) = library.lessons("focus_judge")
    assert "500" in lesson["problem"] and "5e-07" in lesson["fix"]


class Busy(BenchScope):
    def __init__(self):
        super().__init__()
        self.tries = 0

    def act(self, role, **args):
        if role == "optics.focus":
            self.tries += 1
            if self.tries == 1:
                raise ScopeError("the microscope is busy")
        return super().act(role, **args)


def test_a_busy_microscope_is_not_a_lesson(library):
    script = Script([("set_optics_focus", {"defocus_m": 1e-7})], [("set_optics_focus", {"defocus_m": 2e-7})], [("answer", {"good_enough": True})])
    assert run(looped(library), Busy(), model=script)["status"] == "done"
    assert library.lessons("focus_judge") == []
