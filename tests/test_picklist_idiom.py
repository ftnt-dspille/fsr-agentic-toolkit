from fsr_agentic_toolkit.workflows.picklist_idiom import reversed_picklists


class Box:
    lists = {"IncidentStatus", "Comment Type"}

    def get(self, path, params=None):
        return {"hydra:member": [{"name": params["name"]}] if params["name"] in self.lists else []}


def test_reversed_call_is_caught():
    y = "status: \"{{ 'In Progress' | picklist('IncidentStatus') }}\""
    msgs = reversed_picklists(y, Box())
    assert len(msgs) == 1 and "'IncidentStatus' | picklist('In Progress')" in msgs[0]


def test_correct_call_passes():
    assert reversed_picklists("type: \"{{ 'Comment Type' | picklist('Comment') }}\"", Box()) == []


def test_no_box_no_finding():
    assert reversed_picklists("x: \"{{ 'In Progress' | picklist('IncidentStatus') }}\"", None) == []
