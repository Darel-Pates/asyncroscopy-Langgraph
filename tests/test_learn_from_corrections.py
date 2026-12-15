from test_nodes import Script, looped

from workflow_server.graph import run
from workflow_server.learn_from_corrections import Corrections


def test_a_corrected_call_is_a_lesson_and_a_repeat_is_not():
    seen = Corrections()
    assert seen.worked("set_optics_focus", {"defocus_m": 1e-7}) is None
    seen.refused_call("set_optics_focus", {"defocus_m": 500}, "defocus_m must be at most 3e-05")
    problem, fix = seen.worked("set_optics_focus", {"defocus_m": 5e-7})
    assert "500" in problem and "at most" in problem and "5e-07" in fix
    seen.refused_call("set_optics_focus", {"defocus_m": 500}, "too far")
    assert seen.worked("set_optics_focus", {"defocus_m": 500}) is None


def test_an_agent_that_fixes_its_own_units_leaves_a_lesson(library, scope):
    workflow = looped(library)
    script = Script([("set_optics_focus", {"defocus_m": 500.0})], [("set_optics_focus", {"defocus_m": 5e-7})], [("answer", {"good_enough": True})])
    record = run(workflow, scope, model=script)
    assert record["status"] == "done", record["error"]
    lessons = library.lessons("focus_judge")
    assert len(lessons) == 1 and "500" in lessons[0]["problem"] and "5e-07" in lessons[0]["fix"]
