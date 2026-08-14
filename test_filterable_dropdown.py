import unittest
from types import SimpleNamespace
import tkinter as tk

from modern_gui import (
    FilterableOptionMenu,
    ReliableEntry,
    choose_popup_position,
    filter_dropdown_values,
)


class FilterableDropdownTests(unittest.TestCase):
    def setUp(self):
        self.countries = [
            "Egypt",
            "Saudi Arabia",
            "United Arab Emirates",
            "United Kingdom",
            "United States",
            "France",
        ]
        self.languages = ["Arabic", "English", "French", "German", "Spanish", "Turkish"]

    def test_country_filter_is_case_insensitive_and_uses_substrings(self):
        self.assertEqual(filter_dropdown_values(self.countries, "EGY"), ["Egypt"])
        self.assertEqual(
            filter_dropdown_values(self.countries, "unit"),
            ["United Arab Emirates", "United Kingdom", "United States"],
        )
        self.assertEqual(
            filter_dropdown_values(self.countries, "arab"),
            ["Saudi Arabia", "United Arab Emirates"],
        )

    def test_language_filter(self):
        self.assertEqual(filter_dropdown_values(self.languages, "ara"), ["Arabic"])
        self.assertEqual(filter_dropdown_values(self.languages, "fre"), ["French"])
        self.assertEqual(filter_dropdown_values(self.languages, "tur"), ["Turkish"])

    def test_clearing_filter_restores_full_list(self):
        self.assertEqual(filter_dropdown_values(self.countries, ""), self.countries)

    def test_popup_prefers_above_and_does_not_cover_next_form_row(self):
        x, y = choose_popup_position(500, 400, 220, 28, 220, 288, 1920, 1080)
        self.assertEqual((x, y), (500, 112))
        next_row_y = 440
        self.assertFalse(y <= next_row_y < y + 288)


class FilterableDropdownWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import customtkinter as ctk
            cls.root = ctk.CTk()
            cls.root.withdraw()
        except tk.TclError as error:
            raise unittest.SkipTest(f"Tk display is unavailable: {error}")

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "root"):
            cls.root.destroy()

    @staticmethod
    def event(keysym, char=""):
        return SimpleNamespace(keysym=keysym, char=char)

    def test_open_widget_keyboard_path_selects_only_official_value(self):
        import customtkinter as ctk
        variable = ctk.StringVar(master=self.root, value="Egypt")
        widget = FilterableOptionMenu(
            self.root, variable=variable, values=[
                "Egypt", "United Arab Emirates", "United Kingdom", "United States"
            ]
        )
        widget.pack()
        self.root.update()
        widget._open_dropdown_menu()
        for character in "unit":
            widget._entry_keypress(self.event(character, character))
        self.assertEqual(widget._search_buffer, "unit")
        self.assertEqual(
            widget._listbox.get(0, tk.END),
            ("United Arab Emirates", "United Kingdom", "United States"),
        )
        self.assertEqual(variable.get(), "Egypt")
        widget._entry_keypress(self.event("Down"))
        widget._entry_keypress(self.event("Return", "\r"))
        self.assertEqual(variable.get(), "United Kingdom")
        widget.destroy()

    def test_escape_restores_previous_official_value(self):
        import customtkinter as ctk
        variable = ctk.StringVar(master=self.root, value="Arabic")
        widget = FilterableOptionMenu(
            self.root, variable=variable, values=["Arabic", "English", "French"]
        )
        widget.pack()
        self.root.update()
        widget._open_dropdown_menu()
        for character in "xyz":
            widget._entry_keypress(self.event(character, character))
        widget._entry_keypress(self.event("Escape"))
        self.assertEqual(variable.get(), "Arabic")
        self.assertEqual(widget._entry.get(), "Arabic")
        widget.destroy()

    def test_visible_entry_border_focuses_internal_text_control(self):
        import customtkinter as ctk
        variable = ctk.StringVar(master=self.root, value="C")
        widget = ReliableEntry(self.root, textvariable=variable)
        widget.pack()
        self.root.deiconify()
        self.root.update()

        widget._canvas.event_generate(
            "<Button-1>", x=2, y=max(1, widget._canvas.winfo_height() // 2)
        )
        self.root.update()

        self.assertIs(self.root.focus_get(), widget._entry)
        self.assertEqual(widget._entry.cget("state"), "normal")
        widget.destroy()


if __name__ == "__main__":
    unittest.main()
