import json

import pytest
from conftest import clean, workbench

from workflow_server import authoring, library as library_module
from workflow_server.library import Drafts, Library
from workflow_server.proving import Outcome, prove, tries_text


class Judge:
    """A judge that gives the verdicts it was handed, in turn."""
    bench = "bench"

    def __init__(self, *verdicts):
        self.verdicts = list(verdicts)

    def __call__(self, task, book, name):
        assert book.workflow(name).problems() == []
        return self.verdicts.pop(0)


def chain(name, inner=None):
    nodes = {"wait": {"step": "wait", "with": {"seconds": 0}}}
    if inner:
        nodes["inner"] = {"workflow": inner}
    edges = [["start", "wait"], ["wait", "inner"], ["inner", "end"]] if inner else [["start", "wait"], ["wait", "end"]]
    return {"name": name, "description": f"{name} for the tests", "nodes": nodes, "edges": edges}


@pytest.fixture
def drafts(tmp_path):
    book = Drafts(Library(tmp_path / "library.db", seed=False))
    yield book
    book.close()
    book.library.close()


def test_the_library_takes_only_proven_workflows_and_drafts_see_them(drafts):
    with pytest.raises(ValueError, match="only proven"):
        drafts.library.create(chain("helper"))
    drafts.create(chain("helper"))
    drafts.create(chain("top", "helper"))
    assert drafts.library.all() == [] and drafts.proof("top") is None
    with pytest.raises(ValueError, match="not proven"):
        drafts.library.admit(drafts, "top", clean(clean_runs=2))
    assert drafts.library.admit(drafts, "top", clean()) == ["top", "helper"]
    assert [row["name"] for row in drafts.library.all()] == ["helper", "top"]
    assert drafts.library.proof("helper")["via"] == "top" and "3/3 seeds passed, 3 of them" in drafts.library.proof("top")["found"]
    assert [one["name"] for one in drafts.library.proven("tem_autofocus")] == ["top"]
    later = Drafts(drafts.library)
    assert [row["name"] for row in later.all()] == ["helper", "top"] and later.own("top") is None


def test_a_failed_try_is_kept_as_a_note_and_a_proven_workflow_that_fails_loses_its_proof(drafts):
    drafts.create(chain("top"))
    outcome = prove("tem_autofocus", drafts, "top", Judge(clean(passed=3, clean_runs=0)))
    assert outcome == Outcome(outcome.verdict) and drafts.library.all() == []
    tries = drafts.library.trials("tem_autofocus")
    assert tries[0]["errors"] == ["it raised"] and "wait: step wait" in tries[0]["tried"] and "0 of them without a skill error" in tries[0]["found"]
    assert "Earlier tries at tem_autofocus" in tries_text(drafts.library, "tem_autofocus")
    assert prove("tem_autofocus", drafts, "top", Judge(clean())).admitted == ["top"]
    again = Drafts(drafts.library)
    assert prove("tem_autofocus", again, "top", Judge(clean(passed=2))).demoted == ["top"]
    assert drafts.library.latest("top") is None and len(drafts.library.trials("tem_autofocus")) == 2


def test_a_proven_workflow_that_others_use_keeps_its_version(drafts):
    drafts.create(chain("helper"))
    drafts.create(chain("top", "helper"))
    drafts.library.admit(drafts, "top", clean())
    changed = Drafts(drafts.library)
    changed.patch("helper", {"description": "a better helper"})
    changed.create(chain("second", "helper"))
    outcome = prove("eucentric_height", changed, "second", Judge(clean("eucentric_height")))
    assert "helper differs from the proven version that top use" in outcome.refused
    assert drafts.library.latest("second") is None and drafts.library.latest("helper")["spec"]["description"] == "helper for the tests"


def test_deleting_a_proven_workflow_in_drafts_only_hides_it_there(drafts):
    drafts.create(chain("top"))
    drafts.library.admit(drafts, "top", clean())
    fresh = Drafts(drafts.library)
    fresh.delete("top")
    assert fresh.latest("top") is None and fresh.all() == [] and drafts.library.latest("top")
    fresh.create(chain("top"))
    assert fresh.own("top")


def test_a_new_library_admits_shipped_workflows_whose_proof_still_matches(tmp_path, monkeypatch):
    shipped = workbench()
    top = shipped.workflow("tem_autofocus")
    proofs = tmp_path / "proofs.json"
    monkeypatch.setattr(library_module, "shipped_proofs", proofs)
    proofs.write_text(json.dumps({"tem_autofocus": {"workflow": "tem_autofocus", "hash": top.hash(), "verdict": vars(clean())}}))
    book = Library(tmp_path / "library.db")
    names = {row["name"] for row in book.all()}
    assert "tem_autofocus" in names and {one.name for one in top.tree()} == names and "find_particles" not in names
    book.demote("tem_autofocus")
    book.close()
    assert Library(tmp_path / "library.db").latest("tem_autofocus") is None, "a workflow that lost its proof here is not admitted again"
    proofs.write_text(json.dumps({"tem_autofocus": {"workflow": "tem_autofocus", "hash": "0" * 64, "verdict": vars(clean())}}))
    assert Library(":memory:").all() == []
    shipped.close()


def test_cards_say_what_is_proven_and_search_shows_failed_tries(drafts):
    drafts.create(chain("top"))
    drafts.create(chain("draft_only"))
    prove("tem_autofocus", drafts, "draft_only", Judge(clean(clean_runs=1)))
    drafts.library.admit(drafts, "top", clean())
    cards = {card["name"]: card for card in authoring.find(drafts, authoring_finder(drafts), "for the tests")["workflows"]}
    assert cards["top"]["proven"].startswith("as the skill for tem_autofocus: 3/3") and cards["draft_only"]["proven"].startswith("no: a draft")
    assert authoring.find(drafts, authoring_finder(drafts), "draft_only")["failed_tries"][0]["workflow"] == "draft_only"


def authoring_finder(book):
    from workflow_server.search import Finder
    from workflow_server.settings import SearchSettings
    return Finder(book, SearchSettings(model=""))
