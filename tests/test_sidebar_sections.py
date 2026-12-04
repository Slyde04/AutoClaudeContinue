from __future__ import annotations

import unittest
from types import SimpleNamespace

import uiautomation as auto

from autoclaude_continue import chatgpt_uia, claude_uia


class FakePattern:
    def __init__(self, owner: "FakeControl") -> None:
        self.owner = owner

    @property
    def ExpandCollapseState(self):
        return self.owner.expand_state

    def Expand(self) -> None:
        self.owner.expand_calls += 1
        self.owner.expand_state = auto.ExpandCollapseState.Expanded


class FakeControl:
    """The small slice of the UIA control API these adapters touch."""

    def __init__(
        self,
        name: str = "",
        control_type=auto.ControlType.ButtonControl,
        class_name: str = "",
        rect=(0, 0, 300, 30),
        expand_state=None,
        children=(),
    ) -> None:
        self.Name = name
        self.ControlType = control_type
        self.ClassName = class_name
        self.BoundingRectangle = SimpleNamespace(
            left=rect[0], top=rect[1], right=rect[2], bottom=rect[3]
        )
        self.expand_state = expand_state
        self.expand_calls = 0
        self._children = list(children)
        self._parent: FakeControl | None = None
        for child in self._children:
            child._parent = self

    def GetChildren(self):
        return list(self._children)

    def GetParentControl(self):
        return self._parent

    def GetPattern(self, pattern_id):
        if (
            pattern_id == auto.PatternId.ExpandCollapsePattern
            and self.expand_state is not None
        ):
            return FakePattern(self)
        return None


def _claude_sidebar(header_state=auto.ExpandCollapseState.Collapsed):
    header = FakeControl(
        name="Project Alpha",
        rect=(0, 100, 300, 128),
        expand_state=header_state,
        children=[FakeControl(name="Project Alpha", control_type=auto.ControlType.TextControl)],
    )
    chat = FakeControl(
        name="Plan the launch",
        rect=(0, 140, 300, 170),
        children=[FakeControl(name="Plan the launch", control_type=auto.ControlType.TextControl)],
    )
    row = FakeControl(
        control_type=auto.ControlType.GroupControl,
        class_name="relative df-drag-shiftable",
        rect=(0, 140, 300, 170),
        children=[chat],
    )
    section = FakeControl(
        name="Project Alpha",
        control_type=auto.ControlType.GroupControl,
        rect=(0, 130, 300, 500),
        children=[row],
    )
    sidebar = FakeControl(
        name="Sidebar",
        control_type=auto.ControlType.GroupControl,
        rect=(0, 0, 300, 800),
        children=[header, section],
    )
    window = FakeControl(
        name="Claude",
        control_type=auto.ControlType.WindowControl,
        rect=(0, 0, 1200, 800),
        children=[sidebar],
    )
    return window, sidebar, header, chat


class ClaudeSectionTests(unittest.TestCase):
    def test_collapsed_section_is_expanded_before_listing(self):
        window, _sidebar, header, _chat = _claude_sidebar()

        names = claude_uia.list_sidebar_chats(window)

        self.assertEqual(names, ["Plan the launch"])
        self.assertEqual(header.expand_calls, 1)
        self.assertEqual(header.expand_state, auto.ExpandCollapseState.Expanded)

    def test_section_heading_is_not_a_chat_even_when_expanded(self):
        window, _sidebar, header, _chat = _claude_sidebar(
            header_state=auto.ExpandCollapseState.Expanded
        )
        header._parent.ClassName = "relative df-drag-shiftable"

        self.assertFalse(claude_uia._is_chat_button(header, "Project Alpha"))
        self.assertIn("Plan the launch", claude_uia.list_sidebar_chats(window))

    def test_chat_still_requires_the_draggable_row(self):
        _window, _sidebar, _header, chat = _claude_sidebar()
        chat._parent.ClassName = ""

        self.assertFalse(claude_uia._is_chat_button(chat, "Plan the launch"))

    def test_section_chrome_labels_are_rejected(self):
        for label in ("Draggable section", "Section name", "Collapse others"):
            self.assertFalse(
                claude_uia._is_chat_button(FakeControl(name=label), label)
            )


class ChatGPTClaudeSectionTests(unittest.TestCase):
    def _section_row(self, actions, expand_state=None):
        list_item = FakeControl(
            name="Project Alpha",
            control_type=auto.ControlType.ListItemControl,
            rect=(0, 160, 280, 190),
            children=list(actions),
        )
        section_list = FakeControl(
            name="Chats in Project Alpha",
            control_type=auto.ControlType.ListControl,
            rect=(0, 120, 280, 500),
            children=[list_item],
        )
        window = FakeControl(
            name="ChatGPT",
            control_type=auto.ControlType.WindowControl,
            rect=(0, 0, 1200, 800),
            children=[section_list],
        )
        return window, list_item

    def test_disclosure_heading_is_rejected_inside_a_chats_list(self):
        heading = FakeControl(
            name="Project Alpha",
            rect=(0, 160, 280, 190),
            expand_state=auto.ExpandCollapseState.Expanded,
        )
        window, _item = self._section_row([heading])

        self.assertFalse(chatgpt_uia._is_chat_button(heading, "Project Alpha"))

    def test_section_action_row_is_rejected_without_a_disclosure(self):
        heading = FakeControl(name="Project Alpha", rect=(0, 160, 280, 190))
        action = FakeControl(name="Section actions for Project Alpha")
        window, _item = self._section_row([heading, action])

        self.assertFalse(chatgpt_uia._is_chat_button(heading, "Project Alpha"))

    def test_chat_inside_a_section_is_accepted(self):
        chat = FakeControl(name="Plan the launch", rect=(0, 160, 280, 190))
        action = FakeControl(name="Chat actions for Plan the launch")
        window, _item = self._section_row([chat, action])

        self.assertTrue(chatgpt_uia._is_chat_button(chat, "Plan the launch"))


class ExpandSectionsTests(unittest.TestCase):
    def test_only_collapsed_controls_are_expanded(self):
        collapsed = FakeControl(expand_state=auto.ExpandCollapseState.Collapsed)
        expanded = FakeControl(expand_state=auto.ExpandCollapseState.Expanded)
        plain = FakeControl()
        root = FakeControl(
            control_type=auto.ControlType.GroupControl,
            children=[collapsed, expanded, plain],
        )

        count = claude_uia._expand_collapsed_sections(root)

        self.assertEqual(count, 1)
        self.assertEqual(collapsed.expand_calls, 1)
        self.assertEqual(expanded.expand_calls, 0)


if __name__ == "__main__":
    unittest.main()
