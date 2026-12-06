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

    def Exists(self, timeout=0):
        return True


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

    def test_claude_18_list_item_chat_row_is_accepted(self):
        row = FakeControl(
            name="Plan the launch",
            control_type=auto.ControlType.ListItemControl,
            class_name="relative df-drag-shiftable",
            rect=(0, 140, 300, 172),
        )

        self.assertTrue(claude_uia._is_chat_button(row, "Plan the launch"))
        self.assertEqual(claude_uia._chat_row_title(row), "Plan the launch")

    def test_tall_section_container_is_not_a_chat(self):
        container = FakeControl(
            name="Project AlphaPlan the launch",
            control_type=auto.ControlType.ListItemControl,
            class_name="relative df-drag-shiftable",
            rect=(0, 100, 300, 300),
        )

        self.assertFalse(
            claude_uia._is_chat_button(container, "Project AlphaPlan the launch")
        )

    def test_list_item_chat_rows_are_listed(self):
        row = FakeControl(
            name="Plan the launch",
            control_type=auto.ControlType.ListItemControl,
            class_name="relative df-drag-shiftable",
            rect=(0, 140, 300, 172),
            children=[
                FakeControl(
                    name="Plan the launch", control_type=auto.ControlType.TextControl
                )
            ],
        )
        sidebar = FakeControl(
            name="Sidebar",
            control_type=auto.ControlType.GroupControl,
            rect=(0, 0, 300, 800),
            children=[row],
        )
        window = FakeControl(
            name="Claude",
            control_type=auto.ControlType.WindowControl,
            rect=(0, 0, 1200, 800),
            children=[sidebar],
        )

        self.assertEqual(claude_uia.list_sidebar_chats(window), ["Plan the launch"])

    def test_chat_click_target_uses_the_row_link(self):
        link = FakeControl(
            name="Plan the launch",
            control_type=auto.ControlType.HyperlinkControl,
        )
        row = FakeControl(
            name="Plan the launch",
            control_type=auto.ControlType.ListItemControl,
            children=[link],
        )
        plain = FakeControl(
            name="Plan the launch",
            control_type=auto.ControlType.ListItemControl,
        )

        self.assertIs(claude_uia._chat_click_target(row), link)
        self.assertIs(claude_uia._chat_click_target(plain), plain)

    def test_row_visibility_check_rejects_a_clipped_row(self):
        clipped = FakeControl(name="Plan the launch", rect=(10, 850, 290, 882))
        visible = FakeControl(name="Plan the launch", rect=(10, 500, 290, 532))

        self.assertFalse(claude_uia._within_rect(clipped, (0, 0, 300, 865)))
        self.assertTrue(claude_uia._within_rect(visible, (0, 0, 300, 865)))

    def test_select_chat_skips_the_sidebar_when_already_open(self):
        document = FakeControl(
            name="Data analysis project setup - Claude",
            control_type=auto.ControlType.DocumentControl,
        )
        window = FakeControl(
            name="Claude",
            control_type=auto.ControlType.WindowControl,
            children=[document],
        )

        ok, message = claude_uia.select_chat(window, "Data analysis project setup")

        self.assertTrue(ok)
        self.assertIn("already open", message)

    def test_limit_is_read_from_the_retry_button(self):
        class LimitWindow(FakeControl):
            def ButtonControl(self, **kwargs):
                return FakeControl(
                    name="Retry: Usage limit reached. Resets at 6:30 AM.",
                    rect=(0, 700, 300, 730),
                )

            def TextControl(self, **kwargs):
                return FakeControl(name="", control_type=auto.ControlType.TextControl)

        text = claude_uia._direct_limit_text(LimitWindow())

        self.assertEqual(
            text, "Retry: Usage limit reached. Resets at 6:30 AM."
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


class ChatGPTListChatsTests(unittest.TestCase):
    def test_chats_above_the_old_top_cutoff_are_listed(self):
        chat = FakeControl(name="Plan the launch", rect=(10, 100, 290, 130))
        list_item = FakeControl(
            control_type=auto.ControlType.ListItemControl,
            rect=(10, 100, 290, 130),
            children=[
                chat,
                FakeControl(name="Pin chat"),
                FakeControl(name="Chat actions"),
            ],
        )
        sidebar = FakeControl(
            name="Chats",
            control_type=auto.ControlType.GroupControl,
            class_name="navigation",
            rect=(0, 0, 300, 780),
            children=[list_item],
        )
        window = FakeControl(
            name="ChatGPT",
            control_type=auto.ControlType.WindowControl,
            rect=(0, 0, 1200, 800),
            children=[sidebar],
        )

        self.assertEqual(
            chatgpt_uia.list_sidebar_chats(window), ["Plan the launch"]
        )

    def test_window_scan_is_used_when_the_sidebar_group_has_no_rows(self):
        chat = FakeControl(name="Plan the launch", rect=(10, 400, 290, 430))
        list_item = FakeControl(
            control_type=auto.ControlType.ListItemControl,
            rect=(10, 400, 290, 430),
            children=[
                chat,
                FakeControl(name="Pin chat"),
                FakeControl(name="Chat actions"),
            ],
        )
        sidebar = FakeControl(
            name="Chats",
            control_type=auto.ControlType.GroupControl,
            class_name="navigation",
            rect=(0, 0, 300, 780),
        )
        window = FakeControl(
            name="ChatGPT",
            control_type=auto.ControlType.WindowControl,
            rect=(0, 0, 1200, 800),
            children=[sidebar, list_item],
        )

        self.assertEqual(
            chatgpt_uia.list_sidebar_chats(window), ["Plan the launch"]
        )


class ChatGPTToolbarTitleTests(unittest.TestCase):
    def _window(self, *buttons):
        return FakeControl(
            name="ChatGPT",
            control_type=auto.ControlType.WindowControl,
            rect=(0, 0, 1200, 800),
            children=list(buttons),
        )

    def test_promo_button_is_not_a_chat_title(self):
        window = self._window(
            FakeControl(name="Claim offer", rect=(940, 60, 1040, 90))
        )

        self.assertEqual(chatgpt_uia._toolbar_title(window), "")

    def test_real_title_button_is_still_found(self):
        window = self._window(
            FakeControl(name="Claim offer", rect=(940, 60, 1040, 90)),
            FakeControl(name="Project Alpha", rect=(500, 60, 700, 90)),
        )

        self.assertEqual(chatgpt_uia._toolbar_title(window), "Project Alpha")


class ExpandSectionsTests(unittest.TestCase):
    @staticmethod
    def _header(name, state):
        return FakeControl(
            name=name,
            expand_state=state,
            children=[
                FakeControl(name=name, control_type=auto.ControlType.TextControl)
            ],
        )

    def test_only_collapsed_section_headings_are_expanded(self):
        collapsed = self._header("Project Alpha", auto.ExpandCollapseState.Collapsed)
        expanded = self._header("Project Beta", auto.ExpandCollapseState.Expanded)
        plain = FakeControl(name="Plan the launch")
        root = FakeControl(
            control_type=auto.ControlType.GroupControl,
            children=[collapsed, expanded, plain],
        )

        count = claude_uia._expand_collapsed_sections(root)

        self.assertEqual(count, 1)
        self.assertEqual(collapsed.expand_calls, 1)
        self.assertEqual(expanded.expand_calls, 0)

    def test_chatgpt_section_toggle_without_a_text_child_is_expanded(self):
        header = FakeControl(
            name="Study",
            class_name="group/section-toggle -ms-1 flex",
            expand_state=auto.ExpandCollapseState.Collapsed,
        )
        options = FakeControl(
            name="Options for Study",
            class_name="Button-bP61lc",
            expand_state=auto.ExpandCollapseState.Collapsed,
        )
        root = FakeControl(
            control_type=auto.ControlType.GroupControl,
            children=[header, options],
        )

        count = claude_uia._expand_collapsed_sections(root)

        self.assertEqual(count, 1)
        self.assertEqual(header.expand_calls, 1)
        self.assertEqual(options.expand_calls, 0)

    def test_claude_section_heading_is_recognised_by_class(self):
        header = FakeControl(
            name="Pinned",
            class_name="_lvj0sd",
            expand_state=auto.ExpandCollapseState.Collapsed,
        )

        self.assertTrue(claude_uia._is_section_header(header))

    def test_row_overflow_menus_are_not_expanded(self):
        menu = FakeControl(
            name="More options for Project Alpha",
            expand_state=auto.ExpandCollapseState.Collapsed,
            children=[
                FakeControl(
                    name="More options for Project Alpha",
                    control_type=auto.ControlType.TextControl,
                )
            ],
        )
        toggle = FakeControl(
            name="Toggle sessions for Project Alpha",
            expand_state=auto.ExpandCollapseState.Collapsed,
            children=[
                FakeControl(
                    name="StableCore",
                    control_type=auto.ControlType.TextControl,
                )
            ],
        )
        header = self._header("Project Alpha", auto.ExpandCollapseState.Collapsed)
        root = FakeControl(
            control_type=auto.ControlType.GroupControl,
            children=[menu, toggle, header],
        )

        count = claude_uia._expand_collapsed_sections(root)

        self.assertEqual(count, 1)
        self.assertEqual(menu.expand_calls, 0)
        self.assertEqual(toggle.expand_calls, 0)
        self.assertEqual(header.expand_calls, 1)


if __name__ == "__main__":
    unittest.main()
