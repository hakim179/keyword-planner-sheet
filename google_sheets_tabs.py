"""Exact Google Sheets tab resolution without treating zero as missing."""


def resolve_worksheet(spreadsheet, title):
    """Resolve an exact provider title, preserving Unicode and whitespace."""
    requested = str(title)
    for index, worksheet in enumerate(spreadsheet.worksheets()):
        worksheet_title = str(getattr(worksheet, "title", ""))
        sheet_id = getattr(worksheet, "id", None)
        if worksheet_title == requested:
            # Index 0 and sheet ID 0 are both valid; never use truthiness here.
            if index >= 0 and sheet_id is not None:
                return worksheet
            return worksheet
    raise LookupError(f"Google Sheet tab not found: {requested}")
